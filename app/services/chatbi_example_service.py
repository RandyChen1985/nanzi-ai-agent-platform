import json
import logging
import asyncio
import re
from typing import Optional, List, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import delete, desc, update, select
from datetime import datetime

from app.models.chatbi_example import ChatBIExample, ChatBIExampleUsage
from app.models.audit import AgentExecutionTrace, AgentExecutionHistory
from app.models.agent import AIAgent
from app.models.metadata import MetaDataset
from app.core.orm import AsyncSessionLocal
from app.services.config_service import ConfigService
from app.services.ai.ragflow_client import RagFlowClient

logger = logging.getLogger(__name__)

class ExampleService:
    @staticmethod
    async def create_from_feedback(db: AsyncSession, trace_id: str, feedback_type: str, user_id: str = None) -> Optional[ChatBIExample]:
        """
        根据反馈，从 trace 中提取成功的 SQL 并创建经验记录。
        """
        try:
            # 1. ORM 方式查找 Trace
            # 优化：不强制要求 tool_name 必须是 execute_sql_query，只要包含 sql 关键字或 input 中有 SQL 即可
            import re
            stmt = select(AgentExecutionTrace).where(
                AgentExecutionTrace.trace_id == trace_id
            ).order_by(AgentExecutionTrace.step_number.desc())
            
            result = await db.execute(stmt)
            traces = result.scalars().all()
            
            trace = None
            sql_text = None
            dataset_name = None

            for t in traces:
                # 寻找包含 sql 的工具调用，或者 event_type 包含关键信息
                t_name = (t.tool_name or "").lower()
                t_input_raw = t.tool_input
                
                if "sql" in t_name or (t.event_type == "tool" and "sql" in str(t_input_raw).lower()):
                    trace = t
                    try:
                        # 增加空值检查，防止 json.loads 抛出 Expecting value 错误
                        if not t_input_raw:
                            continue
                            
                        # 尝试解析 JSON
                        if isinstance(t_input_raw, dict):
                            input_data = t_input_raw
                        elif isinstance(t_input_raw, str) and t_input_raw.strip():
                            try:
                                input_data = json.loads(t_input_raw)
                            except json.JSONDecodeError:
                                # 如果不是标准 JSON，作为字符串处理
                                input_data = t_input_raw
                        else:
                            input_data = t_input_raw

                        if isinstance(input_data, dict):
                            sql_text = input_data.get("sql") or input_data.get("query")
                            dataset_name = input_data.get("dataset_name")
                        else:
                            # 如果是字符串或解析后的非字典，正则提取
                            sql_match = re.search(r"(SELECT\s+.*)", str(input_data), re.IGNORECASE | re.DOTALL)
                            if sql_match:
                                sql_text = sql_match.group(1).strip()
                    except Exception as parse_err:
                        logger.warning(f"[ExampleService] Skip one trace due to parse error: {parse_err}")
                        continue
                    
                    if sql_text:
                        break

            if not sql_text:
                sql_text = ""
                logger.info(f"[ExampleService] No extractable SQL found in traces for trace_id: {trace_id}, saving as non-SQL example.")
        except Exception as e:
            logger.error(f"[ExampleService] Error during SQL extraction from trace {trace_id}: {e}")
            sql_text = ""

        try:
            # 2. ORM 方式查找 Execution History
            stmt_hist = select(AgentExecutionHistory).where(
                AgentExecutionHistory.trace_id == trace_id
            )
            result_hist = await db.execute(stmt_hist)
            history = result_hist.scalars().first()

            if not history:
                logger.error(f"[ExampleService] Execution history not found for trace_id: {trace_id}")
                return None

            # 3. 解析 Dataset ID
            dataset_id = 0
            if dataset_name:
                stmt_ds = select(MetaDataset.id).where(MetaDataset.name == dataset_name)
                res_ds = await db.execute(stmt_ds)
                dataset_id = res_ds.scalar() or 0

            # 从智能体属性中直接获取智能体的主类型作为案例类别
            category = "general"
            try:
                from app.services.ai.agent_types import resolve_agent_type, AgentType
                stmt_agent = select(AIAgent).where(AIAgent.id == history.agent_id)
                res_agent = await db.execute(stmt_agent)
                agent_obj = res_agent.scalars().first()

                if agent_obj:
                    resolved_type = resolve_agent_type(agent_obj)
                    if resolved_type == AgentType.CHATBI:
                        category = "data_query"
                    elif resolved_type == AgentType.KNOWLEDGE_BASE:
                        category = "knowledge"
                    else:
                        category = "general"
            except Exception as cat_err:
                logger.warning(f"[ExampleService] Failed to resolve category from agent attributes: {cat_err}")
                category = "general"

            # 4. 幂等创建或更新 (ORM 模式)
            stmt_ex = select(ChatBIExample).where(ChatBIExample.trace_id == trace_id)
            result_ex = await db.execute(stmt_ex)
            example = result_ex.scalars().first()

            if not example:
                example = ChatBIExample(
                    trace_id=trace_id,
                    agent_id=history.agent_id,
                    dataset_id=dataset_id,
                    user_query=history.query,
                    sql_text=sql_text,
                    ai_answer=history.summary,
                    category=category,
                    feedback_type=feedback_type,
                    status="pending",
                    user_id=user_id or history.user_id
                )
                db.add(example)
            else:
                example.feedback_type = feedback_type
                example.sql_text = sql_text
                example.ai_answer = history.summary
                if category:
                    example.category = category
                # 不论点赞还是点踩，统一重置为待审核状态，由管理员决定最终状态
                example.status = "pending"
                # 重置同步状态，待审核通过后再次触发同步
                example.rag_sync_status = "pending"
                
            await db.commit()
            await db.refresh(example)

            # 5. 异步触发 AI 增强 (意图还原、背景总结、SQL特征)
            asyncio.create_task(ExampleService._enhance_example_with_llm(example.id))
            
            return example

        except Exception as e:
            await db.rollback()
            logger.error(f"[ExampleService] Error creating from feedback: {str(e)}", exc_info=True)
            return None

    @staticmethod
    async def _enhance_example_with_llm(example_id: int):
        """
        异步调用 LLM 对经验进行“意图增强”和“背景总结”。
        """
        from app.services.ai.config import AgentConfigProvider
        from app.services.ai.runtime.agentscope.compat import HumanMessage

        async with AsyncSessionLocal() as db:
            try:
                # 1. 获取基础数据
                stmt = select(ChatBIExample).where(ChatBIExample.id == example_id)
                res = await db.execute(stmt)
                example = res.scalars().first()
                if not example: return

                # 标记正在增强
                example.enhance_status = "pending"
                await db.commit()

                # 2. 获取对话历史 (最近 3 轮)
                stmt_hist = select(AgentExecutionHistory).where(
                    AgentExecutionHistory.agent_id == example.agent_id,
                    AgentExecutionHistory.user_id == example.user_id
                ).order_by(AgentExecutionHistory.created_at.desc()).limit(5)
                res_hist = await db.execute(stmt_hist)
                histories = res_hist.scalars().all()
                histories.reverse() # 转为正序

                context_text = ""
                for h in histories:
                    context_text += f"User: {h.query}\nAI: {h.summary[:200]}...\n---\n"

                # 3. 构建 Prompt
                sql_part = f"【执行的 SQL】: \n{example.sql_text}\n\n" if example.sql_text else "【执行的 SQL】: 无 SQL (纯对话/知识库问答)\n\n"
                prompt = (
                    "你是一个数据分析与对话专家及提示词工程师。请根据提供的【对话背景】、【问答】和【SQL】(若有)，对该案例进行增强处理。\n\n"
                    "【对话背景】:\n"
                    f"{context_text}\n"
                    "【当前碎片化提问】: " + example.user_query + "\n"
                    f"【AI 回答摘要】: {(example.ai_answer or '')[:300]}\n"
                    + sql_part +
                    "请输出 JSON 格式，包含以下字段：\n"
                    "1. refined_query: 将碎片化提问改写为【独立且完整】的自然语言问题。例如：将“那去年的呢”改写为“查询2025年全年的销售额总额”。\n"
                    "2. context_summary: 简述产生该回答的业务背景和对话脉络（100字以内）。\n"
                    "3. sql_metadata: 一个对象，包含 tables (涉及的物理表名列表，无 SQL 则为 []), query_type (问答/数据查询/聚合等), dimensions (核心维度)。\n"
                )

                llm = await AgentConfigProvider.get_configured_llm(streaming=False)
                response = await llm.ainvoke([HumanMessage(content=prompt)])
                
                # 4. 解析结果
                import re
                content = response.content
                json_match = re.search(r"({.*})", content, re.DOTALL)
                if json_match:
                    data = json.loads(json_match.group(1))
                    example.refined_query = data.get("refined_query")
                    example.context_summary = data.get("context_summary")
                    example.sql_metadata = data.get("sql_metadata")
                    example.enhance_status = "success"
                    
                    await db.commit()
                    logger.info(f"[ExampleEnhance] Successfully enhanced example {example_id}")
                else:
                    raise Exception("LLM output is not a valid JSON block")
            except Exception as e:
                logger.error(f"[ExampleEnhance] AI enhancement failed: {e}")
                try:
                    # 重新获取 example 对象进行状态更新
                    stmt_err = select(ChatBIExample).where(ChatBIExample.id == example_id)
                    res_err = await db.execute(stmt_err)
                    ex_err = res_err.scalars().first()
                    if ex_err:
                        ex_err.enhance_status = "failed"
                        await db.commit()
                except: pass

    @staticmethod
    async def ensure_chatbi_sample_kb_id() -> str:
        """
        确保 chatbi-example-meta 知识库在 RAGFlow 中存在，并将其 ID 写入 system_configs 中。
        如果不存在或失效，则自动创建并写入。
        """
        target_kb_id = await ConfigService.get("chatbi_sample_knowledge_base")
        client = RagFlowClient()
        kb_name = "chatbi-example-meta"
        
        # 1. 探针校验已有的 ID
        if target_kb_id:
            try:
                await client.list_documents(target_kb_id, page_size=1, page=1)
                return target_kb_id
            except Exception as e:
                err = str(e).lower()
                if "not found" in err or "doesn't exist" in err or "you don't own" in err:
                    logger.warning(f"[Example KB] Existing KB {target_kb_id} is invalid/deleted. Will re-fetch or re-create.")
                    target_kb_id = None
                else:
                    logger.warning(f"[Example KB] Probe failed for {target_kb_id}: {e}. Assuming valid for now.")
                    return target_kb_id

        # 2. 如果无有效 ID，先检索同名库
        if not target_kb_id:
            try:
                existing_kbs = await client.list_datasets(name=kb_name)
                match = next((k for k in existing_kbs if k['name'] == kb_name), None)
                if match:
                    target_kb_id = match['id']
                    logger.info(f"[Example KB] Found existing KB in RAGFlow: {target_kb_id}")
                else:
                    logger.info(f"[Example KB] Creating new KB in RAGFlow: {kb_name}")
                    new_kb = await client.create_dataset(
                        name=kb_name,
                        description="ChatBI 优质案例样本库",
                        chunk_method="one"
                    )
                    target_kb_id = new_kb['id']
                
                # 3. 将新获取的 ID 更新回配置中
                if target_kb_id:
                    await ConfigService.update_config_value(
                        key="chatbi_sample_knowledge_base",
                        value=target_kb_id,
                        changed_by="system",
                        change_reason="Auto initialized/corrected ChatBI sample KB"
                    )
            except Exception as e:
                logger.error(f"[Example KB] Failed to ensure KB '{kb_name}': {e}", exc_info=True)
                raise e

        if not target_kb_id:
            raise Exception("Failed to retrieve or create RAGFlow dataset for ChatBI examples")
            
        return target_kb_id

    @staticmethod
    async def _sync_local_vectors(db: AsyncSession, example: ChatBIExample) -> bool:
        """
        将单条案例同步/清理到本地 Redis 向量索引，返回是否成功。

        供 sync_to_ragflow（RAGFlow 模式）与 sync_to_local_redis（本地模式）复用，
        避免重复实现本地 Redis 写入/清理逻辑。
        """
        try:
            from app.services.ai.example_index_service import ExampleIndexService
            from app.services.ai.embedding_client import EmbeddingClient
            if example.status == "approved" and example.feedback_type != "down":
                dataset_name = "通用数据集"
                try:
                    stmt_ds = select(MetaDataset.display_name).where(MetaDataset.id == example.dataset_id)
                    res_ds = await db.execute(stmt_ds)
                    dataset_name = res_ds.scalar() or "通用数据集"
                except Exception:
                    pass

                text_to_embed = example.refined_query or example.user_query
                if text_to_embed:
                    embedding = await EmbeddingClient.embed_text(text_to_embed, use_global=True)
                    await ExampleIndexService.upsert_vector(
                        example_id=example.id,
                        dataset_id=example.dataset_id or 0,
                        dataset_name=dataset_name,
                        question=example.refined_query or example.user_query,
                        raw_query=example.user_query,
                        context_summary=example.context_summary or "",
                        sql_text=example.sql_text,
                        trace_id=example.trace_id or "",
                        agent_id=example.agent_id or "",
                        sql_metadata=example.sql_metadata,
                        embedding=embedding
                    )
            elif example.status in ["deprecated", "rejected"] or example.feedback_type == "down":
                await ExampleIndexService.delete_vector(example.id)
            return True
        except Exception as e:
            logger.error(f"[ExampleSync] Local Redis sync failed for example {example.id}: {e}")
            return False

    @staticmethod
    async def sync_to_local_redis(example_id: int):
        """
        本地模式 (metadata_provider=local) 专用：仅将案例同步到本地 Redis 向量索引，
        不连接 RAGFlow，避免在未部署 RAGFlow 时触发误报 failed。检索时本地模式走
        Redis HNSW KNN，因此该路径足以覆盖本地模式的案例召回。
        """
        async with AsyncSessionLocal() as db:
            try:
                stmt = select(ChatBIExample).where(ChatBIExample.id == example_id)
                result = await db.execute(stmt)
                example = result.scalars().first()
                if not example or example.rag_sync_status == "syncing":
                    return

                example.rag_sync_status = "syncing"
                await db.commit()

                ok = await ExampleService._sync_local_vectors(db, example)
                if not ok:
                    example.rag_sync_status = "failed"
                    example.rag_sync_error = "本地 Redis 向量同步失败，请检查 Redis 与 Embedding 配置"
                    await db.commit()
                    return

                # 本地模式下仅维护本地向量，状态语义自行闭环：
                # 被清理 -> removed；approved 同步成功 -> synced；其余 -> pending
                if example.status in ["deprecated", "rejected"] or example.feedback_type == "down":
                    example.rag_sync_status = "removed"
                    example.rag_doc_id = None
                elif example.status == "approved":
                    example.rag_sync_status = "synced"
                    example.rag_synced_at = datetime.now()
                else:
                    example.rag_sync_status = "pending"
                await db.commit()
                logger.info(f"[ExampleLocalSync] Synced example {example_id} to local Redis vectors.")
            except Exception as e:
                logger.error(f"[ExampleLocalSync] Failed for example {example_id}: {e}", exc_info=True)
                try:
                    stmt_err = select(ChatBIExample).where(ChatBIExample.id == example_id)
                    res_err = await db.execute(stmt_err)
                    ex_err = res_err.scalars().first()
                    if ex_err:
                        ex_err.rag_sync_status = "failed"
                        ex_err.rag_sync_error = str(e)
                        await db.commit()
                except Exception:
                    pass

    @staticmethod
    async def sync_to_ragflow(example_id: int):
        """
        同步经验到 RAGFlow。使用增强后的 Markdown 模板。
        """
        async with AsyncSessionLocal() as db:
            client = RagFlowClient()
            try:
                # 1. 获取最新数据
                stmt = select(ChatBIExample).where(ChatBIExample.id == example_id)
                result = await db.execute(stmt)
                example = result.scalars().first()
                if not example or example.rag_sync_status == "syncing":
                    return

                example.rag_sync_status = "syncing"
                await db.commit()

                # 1.1 联动本地 Redis 同步与清理（供 RAGFlow / 本地模式共用）
                await ExampleService._sync_local_vectors(db, example)

                # 2. 环境检查
                if example.status not in ["approved", "deprecated"]:
                    example.rag_sync_status = "pending"
                    await db.commit()
                    return

                target_kb_id = await ExampleService.ensure_chatbi_sample_kb_id()

                file_name = f"chatbi_{example.trace_id}.md"

                # 3. 清理旧文档
                if example.rag_doc_id:
                    try: await client.delete_documents(target_kb_id, [example.rag_doc_id])
                    except: pass
                
                if example.status == "deprecated" or example.feedback_type == "down":
                    example.rag_doc_id = None
                    example.rag_sync_status = "removed"
                    await db.commit()
                    return

                # 4. 准备增强型 Markdown 模板
                dataset_name = "通用数据集"
                try:
                    stmt_ds = select(MetaDataset.display_name).where(MetaDataset.id == example.dataset_id)
                    res_ds = await db.execute(stmt_ds)
                    dataset_name = res_ds.scalar() or "通用数据集"
                except: pass

                # 核心：Markdown 内容用于 RAG 检索意图
                title = example.refined_query or example.user_query
                content_lines = [
                    f"# AI 优质案例: {title}\n",
                    "## 🎯 核心意图 (Refined Query)",
                    f"{example.refined_query or '尚未自动改写'}\n",
                    "## 🌐 业务背景 (Context Summary)",
                    f"{example.context_summary or '无前置上下文'}\n",
                ]

                if example.sql_text:
                    content_lines.extend([
                        "## 🛠 验证通过的 SQL",
                        "```sql",
                        f"{example.sql_text}",
                        "```\n",
                    ])
                else:
                    content_lines.extend([
                        "## 💬 验证通过的 AI 回答",
                        f"{example.ai_answer or '无回答内容'}\n",
                    ])

                content_lines.extend([
                    "---",
                    "## 🤖 结构化数据 (仅供系统解析，请勿删除)",
                    "```json"
                ])

                # 将所有核心数据打包成 JSON 存放在末尾，确保解析稳定性
                payload = {
                    "id": example.id, # 增加 ID 方便排查
                    "question": example.refined_query or example.user_query,
                    "raw_query": example.user_query,
                    "context_summary": example.context_summary,
                    "sql": example.sql_text,
                    "dataset_name": dataset_name,
                    "metadata": {
                        "trace_id": example.trace_id,
                        "dataset_id": example.dataset_id,
                        "agent_id": example.agent_id,
                        "sql_metadata": example.sql_metadata
                    }
                }
                content_lines.append(json.dumps(payload, ensure_ascii=False, indent=2))
                content_lines.append("```")

                content = "\n".join(content_lines)
                
                # 5. 上传
                blob = content.encode('utf-8')
                new_doc = await client.upload_document(target_kb_id, file_name, blob)
                
                if new_doc and 'id' in new_doc:
                    example.rag_doc_id = new_doc['id']
                    example.rag_sync_status = "synced"
                    example.rag_synced_at = datetime.now()
                    await client.parse_documents(target_kb_id, [new_doc['id']])
                else:
                    raise Exception("RAGFlow upload returned invalid response")
                
                await db.commit()
            except Exception as e:
                logger.error(f"[ExampleSync] Failed: {e}")
                example.rag_sync_status = "failed"
                example.rag_sync_error = str(e)
                await db.commit()

            except Exception as e:
                logger.error(f"[ExampleSync] Sync failed for example {example_id}: {str(e)}")
                # 失败回退
                try:
                    # 重新获取 session 更新状态
                    stmt_err = update(ChatBIExample).where(ChatBIExample.id == example_id).values(
                        rag_sync_status="failed",
                        rag_sync_error=str(e)
                    )
                    await db.execute(stmt_err)
                    await db.commit()
                except: pass

    @staticmethod
    async def _cleanup_remote_by_name(client: RagFlowClient, kb_id: str, file_name: str):
        """
        已合并入 sync_to_ragflow，仅保留作为兼容或后续扩展使用。
        """
        try:
            docs = await client.list_documents(kb_id, name=file_name)
            to_delete = [d['id'] for d in docs if d['name'] == file_name]
            if to_delete:
                await client.delete_documents(kb_id, to_delete)
        except Exception as e:
            logger.warning(f"[ExampleSync] Cleanup failed: {e}")

    @staticmethod
    def _resolve_effective_dataset_ids(
        dataset_id: Optional[int] = None,
        dataset_ids: Optional[List[int]] = None,
    ) -> Optional[List[int]]:
        if dataset_ids is None and dataset_id is None:
            return None
        resolved: List[int] = []
        seen: set[int] = set()
        for raw in ([dataset_id] if dataset_id is not None else []) + list(dataset_ids or []):
            try:
                val = int(raw)
            except (TypeError, ValueError):
                continue
            if val not in seen:
                seen.add(val)
                resolved.append(val)
        return resolved

    @staticmethod
    async def _filter_examples_by_dataset_ids(
        examples: List[Dict[str, Any]],
        dataset_ids: Optional[List[int]],
    ) -> List[Dict[str, Any]]:
        """RAGFlow 模式下按绑定数据集过滤检索案例（fail-closed）。"""
        if dataset_ids is None:
            return examples
        if not dataset_ids or not examples:
            return []
        allowed_id_set = {int(item) for item in dataset_ids}
        allowed_names: set[str] = set()
        try:
            async with AsyncSessionLocal() as db:
                rows = (
                    await db.execute(
                        select(MetaDataset.id, MetaDataset.name, MetaDataset.display_name).where(
                            MetaDataset.id.in_(sorted(allowed_id_set))
                        )
                    )
                ).all()
                for _id, name, display_name in rows:
                    if name:
                        allowed_names.add(str(name).strip().casefold())
                    if display_name:
                        allowed_names.add(str(display_name).strip().casefold())
        except Exception as exc:  # noqa: BLE001 - 强绑定场景查不到名称时按 fail-closed 过滤
            logger.warning("[ExampleSearch] 解析绑定数据集名称失败，按严格 ID 过滤: %s", exc)

        kept: List[Dict[str, Any]] = []
        for ex in examples:
            ex_ds_id = ex.get("dataset_id")
            if ex_ds_id is not None:
                try:
                    if int(ex_ds_id) in allowed_id_set:
                        kept.append(ex)
                        continue
                except (TypeError, ValueError):
                    pass
            ex_ds_name = str(ex.get("dataset_name") or "").strip().casefold()
            if ex_ds_name and ex_ds_name in allowed_names:
                kept.append(ex)
        return kept

    @staticmethod
    async def search_examples(query: str, dataset_id: int = None, dataset_ids: Optional[List[int]] = None, top_k: int = None, history: List[Any] = None, stats_dump: Dict = None, provider_override: str = None, threshold_override: float = None, vector_weight_override: float = None, require_sql: bool = True) -> List[Dict[str, Any]]:
        """
        从经验库中检索相似案例。支持意图改写（De-contextualization）。

        `require_sql`（默认 True）控制是否仅返回带 SQL 的案例：
        - True：沿用历史行为，丢弃无 SQL 的案例（适用于 ChatBI SQL 生成，避免无 SQL
          问答混入 few-shot prompt）；
        - False：不强制要求 SQL，无 SQL 的纯问答/知识库案例也会被保留并带出
          `ai_answer` / `context_summary`，供通用智能体或知识库问答参考历史优质回答。

        `stats_dump`（可选）为调用方传入的 dict 引用：若提供，函数会把本次检索的过程统计
        （模式、top_k、相似度阈值、召回数 / 阈值过滤数、MySQL 兜底命中数等）写入其中，
        以便思考卡片等表面透出"为什么没命中"的诊断信息。返回类型保持不变。

        `provider_override` / `threshold_override` / `vector_weight_override`（可选）供
        检索测试等场景临时覆盖系统配置：默认均为 None 时不改变任何既有行为；传入后
        分别覆盖 `metadata_provider` 检索模式、`chatbi_sample_similarity_threshold`
        相似度阈值与 `chatbi_sample_vector_similarity_weight` 向量权重。
        """
        try:
            # 动态获取 Top K 检索条数
            if top_k is None:
                top_k_str = await ConfigService.get("chatbi_sample_top_k")
                top_k = int(top_k_str) if top_k_str and top_k_str.isdigit() else 5

            logger.info(f"[ExampleSearch] >>> Start searching examples for query: '{query}' (top_k={top_k})")
            
            def _apply_stats(stats: Dict[str, Any]) -> None:
                if stats_dump is not None:
                    stats_dump.update(stats)

            effective_dataset_ids = ExampleService._resolve_effective_dataset_ids(
                dataset_id=dataset_id,
                dataset_ids=dataset_ids,
            )
            if effective_dataset_ids is not None and not effective_dataset_ids:
                _apply_stats({"query": query, "top_k": top_k, "valid_sql_after_filter": 0})
                return []

            # 1. 意图改写：如果 query 太短或包含代词，尝试根据 history 进行改写
            search_query = query
            if history and (len(query) < 8 or any(p in query for p in ["那", "它", "这个", "之前", "上一个", "刚才", "统计结果"])):
                try:
                    search_query = await ExampleService._rewrite_query_for_search(query, history)
                    logger.info(f"[ExampleSearch] Intent Rewritten: '{query}' -> '{search_query}'")
                except Exception as ree:
                    logger.warning(f"[ExampleSearch] Intent rewrite failed: {ree}")

            # 2. 判断服务模式
            metadata_provider = provider_override or (await ConfigService.get("metadata_provider"))
            if metadata_provider == "local":
                logger.info("[ExampleSearch] Using Local Redis HNSW Vector Search")
                _apply_stats({"query": query, "rewritten_query": search_query, "top_k": top_k, "mode": "local"})
                threshold_str = await ConfigService.get("chatbi_sample_similarity_threshold")
                if threshold_override is not None:
                    similarity_threshold = float(threshold_override)
                else:
                    similarity_threshold = float(threshold_str) if threshold_str else 0.4
                _apply_stats({"similarity_threshold": similarity_threshold})
                try:
                    from app.services.ai.example_index_service import ExampleIndexService
                    from app.services.ai.embedding_client import EmbeddingClient
                    
                    query_embedding = await EmbeddingClient.embed_text(search_query, use_global=True)
                    authorized_dataset_ids = effective_dataset_ids
                    
                    examples = await ExampleIndexService.search_knn(
                        query_embedding=query_embedding,
                        authorized_dataset_ids=authorized_dataset_ids,
                        top_k=top_k
                    )
                    _apply_stats({"vector_recalled": len(examples)})
                    
                    # 关联读取并应用相似度阈值过滤；require_sql=True 时额外丢弃 sql 为空的案例，
                    # 防止无 SQL 问答混入 SQL 生成 Prompt 中；require_sql=False 时保留无 SQL 通用问答。
                    def _passes_sql_filter(ex) -> bool:
                        if not require_sql:
                            return True
                        return bool(ex.get("sql") and str(ex.get("sql")).strip())

                    filtered_examples = [
                        ex for ex in examples 
                        if ex.get("similarity", 0.0) >= similarity_threshold
                        and _passes_sql_filter(ex)
                    ]
                    _apply_stats({"valid_sql_after_filter": len(filtered_examples)})
                    
                    logger.info(f"[ExampleSearch] Local Redis search returned {len(examples)} examples, filtered to {len(filtered_examples)} valid examples above threshold ({similarity_threshold}) (require_sql={require_sql}).")
                    if filtered_examples:
                        return filtered_examples
                    
                    logger.info("[ExampleSearch] Local Redis search returned empty or no valid SQL examples passed threshold. Falling back to MySQL LIKE search.")
                    fallback_kwargs: Dict[str, Any] = {"require_sql": require_sql}
                    if dataset_ids is not None:
                        fallback_kwargs["dataset_ids"] = effective_dataset_ids
                    fb = await ExampleService._search_mysql_fallback(
                        search_query,
                        dataset_id,
                        top_k,
                        **fallback_kwargs,
                    )
                    _apply_stats({
                        "mysql_fallback_hits": len(fb),
                        "mysql_keywords": search_query.split(),
                    })
                    return fb
                except Exception as local_err:
                    logger.warning(f"[ExampleSearch] Local Redis search failed: {local_err}. Falling back to MySQL LIKE search.")
                    fallback_kwargs = {"require_sql": require_sql}
                    if dataset_ids is not None:
                        fallback_kwargs["dataset_ids"] = effective_dataset_ids
                    fb = await ExampleService._search_mysql_fallback(
                        search_query,
                        dataset_id,
                        top_k,
                        **fallback_kwargs,
                    )
                    _apply_stats({
                        "mysql_fallback_hits": len(fb),
                        "mysql_keywords": search_query.split(),
                    })
                    return fb

            # 3. 走 RAGFlow 检索逻辑
            _apply_stats({"query": query, "rewritten_query": search_query, "top_k": top_k, "mode": "ragflow"})
            try:
                target_kb_id = await ExampleService.ensure_chatbi_sample_kb_id()
            except Exception as e:
                logger.warning(f"[ExampleSearch] Skip: Failed to ensure 'chatbi_sample_knowledge_base': {e}")
                return []

            # 动态获取检索配置
            threshold_str = await ConfigService.get("chatbi_sample_similarity_threshold")
            weight_str = await ConfigService.get("chatbi_sample_vector_similarity_weight")
            
            if threshold_override is not None:
                similarity_threshold = float(threshold_override)
            else:
                similarity_threshold = float(threshold_str) if threshold_str else 0.4
            if vector_weight_override is not None:
                vector_weight = float(vector_weight_override)
            else:
                vector_weight = float(weight_str) if weight_str else 0.5
            _apply_stats({"similarity_threshold": similarity_threshold, "vector_similarity_weight": vector_weight})

            logger.info(f"[ExampleSearch] RAGFlow Params: KB_ID={target_kb_id}, Query='{search_query}', Threshold={similarity_threshold}, VectorWeight={vector_weight}, TopK={top_k}")

            client = RagFlowClient()
            # 语义检索
            results = await client.retrieve(
                search_query, 
                [target_kb_id], 
                top_n=top_k, 
                similarity_threshold=similarity_threshold,
                vector_similarity_weight=vector_weight
            )
            
            logger.info(f"[ExampleSearch] RAGFlow returned {len(results)} raw chunks.")
            _apply_stats({"vector_recalled": len(results)})
            
            examples = []
            for i, res in enumerate(results):
                content = res.get("content", "")
                similarity = res.get("similarity", 0)

                # 优先尝试解析末尾的结构化 JSON 块
                json_match = re.search(r"```json\n(.*?)\n```", content, re.DOTALL)
                if json_match:
                    try:
                        data = json.loads(json_match.group(1))
                        sql_val = data.get("sql")
                        # 默认丢弃无 sql 的案例（require_sql=True）；工具类通用调用可关闭该过滤
                        if require_sql and (not sql_val or not str(sql_val).strip()):
                            logger.info(f"[ExampleSearch] Discarding example #{data.get('id')} because sql is empty.")
                            continue

                        examples.append({
                            "id": data.get("id"),
                            "dataset_id": data.get("dataset_id"),
                            "question": data.get("question") or data.get("raw_query"),
                            "sql": sql_val.strip() if sql_val else "",
                            "ai_answer": data.get("ai_answer") or "",
                            "context_summary": data.get("context_summary"),
                            "dataset_name": data.get("dataset_name"),
                            "trace_id": data.get("metadata", {}).get("trace_id"),
                            "sql_metadata": data.get("metadata", {}).get("sql_metadata"),
                            "similarity": similarity
                        })
                        continue
                    except Exception as je:
                        logger.warning(f"[ExampleSearch] Failed to parse JSON block in chunk {i+1}: {je}")

                # 兜底方案：正则匹配
                q_match = re.search(r"## (?:🎯 )?核心意图.*?\n+(.*?)\n+##", content, re.DOTALL | re.IGNORECASE)
                sql_match = re.search(r"```sql\n(.*?)\n```", content, re.DOTALL | re.IGNORECASE)
                extracted_sql = sql_match.group(1).strip() if sql_match else ""
                
                if q_match and (extracted_sql or not require_sql):
                    examples.append({
                        "question": q_match.group(1).strip(),
                        "sql": extracted_sql,
                        "ai_answer": "",
                        "similarity": similarity
                    })
            
            if effective_dataset_ids is not None:
                examples = await ExampleService._filter_examples_by_dataset_ids(
                    examples, effective_dataset_ids
                )
            logger.info(f"[ExampleSearch] Final Matched Examples: {len(examples)} (After parsing)")
            _apply_stats({"valid_sql_after_filter": len(examples)})
            return examples
        except Exception as e:
            logger.error(f"[ExampleSearch] Search execution exception: {e}", exc_info=True)
            return []

    @staticmethod
    async def _search_mysql_fallback(query: str, dataset_id: int = None, top_k: int = 5, require_sql: bool = True, dataset_ids: Optional[List[int]] = None) -> List[Dict[str, Any]]:
        """
        MySQL keyword search fallback for ChatBI examples.
        """
        from sqlalchemy import or_
        from app.models.metadata import MetaDataset
        effective_dataset_ids = ExampleService._resolve_effective_dataset_ids(
            dataset_id=dataset_id,
            dataset_ids=dataset_ids,
        )
        if effective_dataset_ids is not None and not effective_dataset_ids:
            return []
        async with AsyncSessionLocal() as db:
            try:
                stmt = select(ChatBIExample).where(
                    ChatBIExample.status == "approved"
                )
                if effective_dataset_ids is not None:
                    stmt = stmt.where(ChatBIExample.dataset_id.in_(effective_dataset_ids))
                    
                words = [w for w in query.split() if w.strip()]
                if words:
                    conds = []
                    for w in words:
                        conds.append(ChatBIExample.user_query.like(f"%{w}%"))
                        conds.append(ChatBIExample.refined_query.like(f"%{w}%"))
                        conds.append(ChatBIExample.sql_text.like(f"%{w}%"))
                    stmt = stmt.where(or_(*conds))
                
                stmt = stmt.limit(top_k)
                res = await db.execute(stmt)
                examples = res.scalars().all()
                
                # Fetch dataset names
                dataset_ids = list(set([ex.dataset_id for ex in examples if ex.dataset_id]))
                dataset_name_map = {}
                if dataset_ids:
                    stmt_ds = select(MetaDataset.id, MetaDataset.display_name).where(MetaDataset.id.in_(dataset_ids))
                    res_ds = await db.execute(stmt_ds)
                    for row in res_ds.all():
                        dataset_name_map[row[0]] = row[1]
                        
                result_list = []
                for ex in examples:
                    if require_sql and (not ex.sql_text or not ex.sql_text.strip()):
                        continue
                    result_list.append({
                        "id": ex.id,
                        "question": ex.refined_query or ex.user_query,
                        "sql": ex.sql_text.strip() if ex.sql_text else "",
                        "ai_answer": ex.ai_answer or "",
                        "context_summary": ex.context_summary or "",
                        "dataset_name": dataset_name_map.get(ex.dataset_id) or "通用数据集",
                        "trace_id": ex.trace_id or "",
                        "sql_metadata": ex.sql_metadata,
                        "similarity": 0.35
                    })
                logger.info(f"[ExampleSearch] MySQL Fallback retrieved {len(result_list)} examples.")
                return result_list
            except Exception as db_err:
                logger.error(f"[ExampleSearch] MySQL Fallback search failed: {db_err}")
                return []

    @staticmethod
    async def _rewrite_query_for_search(query: str, history: List[Any]) -> str:
        """
        利用 LLM 进行搜索意图改写，去除对上下文的依赖。
        """
        from app.services.ai.config import AgentConfigProvider
        from app.services.ai.runtime.agentscope.compat import HumanMessage
        
        # 仅取最近 3 轮历史
        recent_history = history[-6:] if len(history) > 6 else history
        hist_text = ""
        for m in recent_history:
            role = "User" if m.__class__.__name__ == "HumanMessage" else "Assistant"
            content = m.content if hasattr(m, "content") else str(m)
            hist_text += f"{role}: {content[:100]}\n"

        prompt = (
            "你是一个搜索优化助手。请根据对话历史，将用户的【最新提问】改写为一个【独立、完整、且包含具体名词】的查询语句，以便于在知识库中进行语义检索。\n\n"
            "要求：\n"
            "1. 补全代词（如：那这个、它、之前那个、那个人的等）。\n"
            "2. 提取核心业务实体和指标。\n"
            "3. 只输出改写后的句子，不要任何解释。\n\n"
            "【历史记录】:\n" + hist_text + "\n"
            "【最新提问】: " + query + "\n\n"
            "【改写后查询词】:"
        )
        
        llm = await AgentConfigProvider.get_configured_llm(streaming=False)
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content.strip().strip('"').strip("'")
    def build_few_shot_prompt(examples: List[Dict[str, Any]]) -> str:
        """
        将检索到的案例构建为 Few-Shot Prompt 块。
        【优化】：
        - 阈值从 0.80 降至 0.65，让强力引导在实际场景中更容易触发
        - 明确"必须复用 / 允许适配 / 禁止改动"三层边界，避免模型走极端
        - 相似度用语义标签代替数字，减少无意义信息
        - 第一个（最高相似度）案例加⭐标记，明确优先级
        """
        if not examples:
            return ""

        max_sim = max([ex.get('similarity', 0) for ex in examples]) if examples else 0

        # 相似度 → 语义标签（给模型看，不是给人看）
        def _sim_label(sim: float) -> str:
            if sim >= 0.65: return "【极高匹配】"
            if sim >= 0.50: return "【较高匹配】"
            return "【供参考】"

        prompt_lines = [
            "\n## 💡 核心参考案例库 (Matched Examples Library)\n",
            "系统已从【ChatBI 经验库】中检索到以下经过人工验证的历史优质 SQL 案例。\n"
        ]

        # 分级核心指令：阈值降为 0.65
        if max_sim >= 0.65:
            prompt_lines.append(
                "> **【强制参考指令】** 发现与用户问题高度匹配的历史案例。请严格遵守以下三层规则：\n"
                "> \n"
                "> ✅ **【必须复用】**：物理表名（FROM/JOIN 中的表）、多表 JOIN 连接关系、核心聚合函数（SUM/COUNT/AVG/窗口函数等）\n"
                "> 🔧 **【允许适配】**：WHERE 条件中的时间范围、筛选值、SELECT 字段的别名，根据用户当前问题灵活调整\n"
                "> ❌ **【禁止改动】**：除非 Schema 明确显示该表不存在，否则不得替换案例中的核心表名\n"
            )
        else:
            prompt_lines.append(
                "> **【参考准则】** 以下案例提供选表逻辑参考：\n"
                "> \n"
                "> ✅ **【必须复用】**：物理表名（FROM/JOIN）、已验证的 JOIN 关系\n"
                "> 🔧 **【允许适配】**：WHERE 条件、时间范围、SELECT 字段\n"
                "> ❌ **【禁止随意替换】**：不要用其他未经验证的表替代案例中的核心表\n"
            )

        for i, ex in enumerate(examples, 1):
            sim = ex.get('similarity', 0)
            label = _sim_label(sim)
            ds_info = f" [数据集: {ex['dataset_name']}]" if ex.get('dataset_name') else ""

            # 第一个案例（最高相似度）加⭐优先标记
            if i == 1 and max_sim >= 0.50:
                prompt_lines.append(f"### ⭐ 案例 1 {label}{ds_info}（最优先参考）")
            else:
                prompt_lines.append(f"### 案例 {i} {label}{ds_info}")

            prompt_lines.append(f"- **历史问题**: {ex['question']}")

            if ex.get('context_summary'):
                prompt_lines.append(f"- **业务背景**: {ex['context_summary']}")

            if ex.get('sql_metadata') and isinstance(ex['sql_metadata'], dict):
                meta = ex['sql_metadata']
                logic_parts = []
                if meta.get('query_type'): logic_parts.append(f"查询类型: {meta['query_type']}")
                if meta.get('dimensions'): logic_parts.append(f"核心维度: {', '.join(meta['dimensions'])}")
                if logic_parts:
                    prompt_lines.append(f"- **专家策略**: {' | '.join(logic_parts)}")

            if ex.get('sql'):
                prompt_lines.append("- **验证通过的 SQL（核心表和 JOIN 逻辑必须复用）**:")
                prompt_lines.append(f"```sql\n{ex['sql']}\n```\n")
            elif ex.get('ai_answer'):
                prompt_lines.append(f"- **标准参考回答**: {ex.get('ai_answer')}\n")

        prompt_lines.append(
            "---\n"
            "**最终提醒**：\n"
            "1. 优先复用相关案例中的解题逻辑与选表策略\n"
            "2. 案例中的表名和结构已经过业务验证，请优先参考\n"
        )
        return "\n".join(prompt_lines)

    @staticmethod
    def build_few_shot_reminder(examples: List[Dict[str, Any]]) -> str:
        """
        构建精简版"二次提醒"，在 get_dataset_schema 返回后注入。
        目的：让模型在看完实时 Schema 后马上重新聚焦到案例 SQL 逻辑，
        而不是完全被新鲜的 Schema 数据带偏。
        内容刻意精简，不重复完整 SQL，避免过度占用 context window。
        """
        if not examples:
            return ""

        lines = [
            "⚠️ **【经验库二次提醒】** 在回答或生成 SQL 之前，请务必回顾以下经过人工验证的历史案例核心逻辑：\n"
        ]

        for i, ex in enumerate(examples, 1):
            question = ex.get("question", "")
            sql = ex.get("sql", "")
            sql_meta = ex.get("sql_metadata") or {}
            context = ex.get("context_summary", "")
            sim = ex.get("similarity", 0)

            # 从 sql_metadata 提取关键信息
            tables = sql_meta.get("tables", [])
            query_type = sql_meta.get("query_type", "")
            dimensions = sql_meta.get("dimensions", [])

            # 若无 sql_metadata，从 SQL 里简单提取表名
            if not tables and sql:
                import re as _re
                tables = _re.findall(r'\bFROM\s+(\w+)|\bJOIN\s+(\w+)', sql, _re.IGNORECASE)
                tables = [t for pair in tables for t in pair if t]

            case_lines = [f"**案例 {i}** (相似度: {sim:.2f}): {question}"]
            if context:
                case_lines.append(f"  - 业务背景: {context}")
            if tables:
                case_lines.append(f"  - 📌 核心表: `{'`, `'.join(tables)}`（请优先从这些表查询）")
            if query_type:
                case_lines.append(f"  - 查询类型: {query_type}" + (f" | 核心维度: {', '.join(dimensions)}" if dimensions else ""))
            # 仅展示前3行 SQL 或 回答作为线索
            if sql:
                sql_preview = "\n".join(sql.strip().splitlines()[:3])
                if len(sql.strip().splitlines()) > 3:
                    sql_preview += "\n  ..."
                case_lines.append(f"  - SQL 逻辑线索:\n```sql\n{sql_preview}\n```")
            elif ex.get('ai_answer'):
                answer_preview = ex['ai_answer'][:100]
                case_lines.append(f"  - 参考回答线索: {answer_preview}...")

            lines.append("\n".join(case_lines))

        lines.append(
            "\n**执行要求**：请基于以上案例的表选择和 SQL 结构，结合你刚查到的表字段，生成最终 SQL。"
            "若案例中的表名在当前 Schema 中存在，必须优先使用。"
        )
        return "\n\n".join(lines)

    @staticmethod
    async def record_usage(example_ids: List[int], trace_id: str, similarities: List[float] = None):
        """
        记录经验库案例的引用情况。
        """
        if not example_ids:
            return
            
        async with AsyncSessionLocal() as db:
            try:
                # 1. 更新主表引用计数
                stmt = update(ChatBIExample).where(
                    ChatBIExample.id.in_(example_ids)
                ).values(use_count=ChatBIExample.use_count + 1)
                await db.execute(stmt)

                # 2. 插入详细引用流水
                for i, eid in enumerate(example_ids):
                    sim = similarities[i] if similarities and i < len(similarities) else None
                    usage = ChatBIExampleUsage(
                        example_id=eid,
                        trace_id=trace_id,
                        similarity=sim
                    )
                    db.add(usage)
                
                await db.commit()
                logger.info(f"[ExampleUsage] Recorded usage for {example_ids} in trace {trace_id}")
            except Exception as e:
                logger.error(f"[ExampleUsage] Failed to record usage: {e}")

    @staticmethod
    async def audit_example(db: AsyncSession, example_id: int, status: str) -> bool:
        """
        审核经验记录 (支持联动删除 RAGFlow)。
        """
        stmt = select(ChatBIExample).where(ChatBIExample.id == example_id)
        result = await db.execute(stmt)
        example = result.scalars().first()
        if not example:
            return False

        # 数据查询类型的案例在审核通过 (approved) 时必须具备有效 SQL
        if status == "approved" and example.category == "data_query":
            if not example.sql_text or not example.sql_text.strip():
                raise ValueError("数据查询类型的案例必须包含有效的 SQL 语句才能通过审核")
        
        # 联动删除逻辑增强：不仅是 deprecated，如果是 rejected 也需要同步清理远程数据
        if status in ["deprecated", "rejected"] and example.rag_doc_id:
            try:
                target_kb_id = await ExampleService.ensure_chatbi_sample_kb_id()
                client = RagFlowClient()
                await client.delete_documents(target_kb_id, [example.rag_doc_id])
                example.rag_doc_id = None
                example.rag_sync_status = "removed"
            except Exception as e:
                logger.error(f"[ExampleAudit] Failed to delete from RAGFlow during audit: {e}")

        example.status = status
        await db.commit()
        return True

    @staticmethod
    async def delete_example(db: AsyncSession, example_id: int) -> bool:
        """物理删除一条「已废弃」案例，并清理向量索引、远程文档与引用流水。

        删除只对 `deprecated` 开放：待审核/已通过/已驳回的案例必须先在列表里
        「废弃」再删除，避免一次点击抹掉仍需留痕的审核记录。

        向量与 RAGFlow 侧的清理失败只记日志、不阻断删除——远程残留会让本地
        永远删不掉脏数据，删库行才是用户要求的结果（残留可再靠一键同步兜底）。

        :return: True 表示已删除；False 表示记录不存在（幂等友好）。
        :raises ValueError: 记录存在但不是「已废弃」状态。
        """
        stmt = select(ChatBIExample).where(ChatBIExample.id == example_id)
        result = await db.execute(stmt)
        example = result.scalars().first()
        if not example:
            return False
        if example.status != "deprecated":
            raise ValueError("只有「已废弃」状态的案例允许删除，请先废弃该案例")

        rag_doc_id = example.rag_doc_id
        if rag_doc_id:
            try:
                target_kb_id = await ExampleService.ensure_chatbi_sample_kb_id()
                client = RagFlowClient()
                await client.delete_documents(target_kb_id, [rag_doc_id])
            except Exception as e:
                logger.error(
                    "[ExampleDelete] Failed to delete RAGFlow doc %s for example %s: %s",
                    rag_doc_id, example_id, e,
                )

        try:
            from app.services.ai.example_index_service import ExampleIndexService
            await ExampleIndexService.delete_vector(example_id)
        except Exception as e:
            logger.error(
                "[ExampleDelete] Failed to delete local vector for example %s: %s",
                example_id, e,
            )

        try:
            # 引用流水是纯统计明细，案例都不存在了留着只会污染统计
            await db.execute(
                delete(ChatBIExampleUsage).where(ChatBIExampleUsage.example_id == example_id)
            )
            await db.delete(example)
            await db.commit()
        except Exception:
            await db.rollback()
            raise

        logger.info("[ExampleDelete] Permanently deleted deprecated example %s", example_id)
        return True
