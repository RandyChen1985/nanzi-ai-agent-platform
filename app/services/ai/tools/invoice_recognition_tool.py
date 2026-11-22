"""国内发票 / 海外 Invoice 结构化识别工具。"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import Any, Dict

from app.services.ai.invoice.pdf_page import PdfRenderError, render_pdf_first_page_to_png
from app.services.ai.invoice.pipeline import image_path_to_data_url, run_invoice_recognition
from app.services.ai.invoice.schema import build_result_shell
from app.services.ai.invoice.vision_chain import (
    invoke_vision_json,
    resolve_default_verify_mode,
    resolve_invoice_vision_chain,
    resolve_verify_mode,
)
from app.services.ai.tools.system_executive_tools import validate_safe_path
from app.services.ai.tools.tool_compat import tool

logger = logging.getLogger(__name__)

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_PDF_EXTS = {".pdf"}


def build_invoice_metadata(result: Dict[str, Any]) -> Dict[str, Any]:
    """从 Tool 结果构造思考卡安全元数据（不含票面原文）。"""
    conflicts = []
    if isinstance(result.get("candidates"), dict):
        conflicts = sorted(str(k) for k in result["candidates"].keys())
    needs_confirm = result.get("needs_user_confirm")
    if not conflicts and isinstance(needs_confirm, list):
        conflicts = [str(k) for k in needs_confirm if str(k) != "region"]
    secondary = result.get("secondary_triggered")
    if secondary is None:
        secondary = result.get("_secondary_triggered")
    return {
        "verify_mode_applied": result.get("verify_mode_applied"),
        "models_used": list(result.get("models_used") or []),
        "conflict_fields": conflicts,
        "ok": bool(result.get("ok")),
        "error_code": result.get("error_code"),
        "timing_ms": result.get("timing_ms"),
        "secondary_triggered": bool(secondary),
    }


@tool
async def recognize_invoice(
    path: str,
    region: str = "auto",
    verify_mode: str = "",
) -> str:
    """
    识别国内增值税发票或海外 Invoice，返回固定结构的 JSON（字段、校验警告、需用户确认项）。
    用户上传发票/invoice 图片或 PDF、要求抽取价税合计、税号、票号、币种等结构化字段时应调用本工具。
    支持 verify_mode=auto（默认，条件复核）/ always（双模型始终互验）/ off（仅主抽）。

    Args:
        path: 工作区内图片或 PDF 路径。
        region: auto | cn | overseas，默认 auto。
        verify_mode: auto | always | off；空则用系统默认。
    """
    result: Dict[str, Any]
    try:
        try:
            abs_path = validate_safe_path(path)
        except ValueError as exc:
            result = build_result_shell(
                ok=False,
                error_code="path_invalid",
                error_message=str(exc),
                verify_mode_applied=resolve_verify_mode(verify_mode, None),
            )
            return json.dumps(result, ensure_ascii=False)

        if not os.path.exists(abs_path) or os.path.isdir(abs_path):
            result = build_result_shell(
                ok=False,
                error_code="path_invalid",
                error_message=f"文件不存在: {path}",
                verify_mode_applied=resolve_verify_mode(verify_mode, None),
            )
            return json.dumps(result, ensure_ascii=False)

        ext = os.path.splitext(abs_path)[1].lower()
        if ext not in _IMAGE_EXTS | _PDF_EXTS:
            result = build_result_shell(
                ok=False,
                error_code="unsupported_file",
                error_message=f"不支持的文件类型: {ext}",
                verify_mode_applied=resolve_verify_mode(verify_mode, None),
            )
            return json.dumps(result, ensure_ascii=False)

        image_path = abs_path
        tmp_png = None
        if ext in _PDF_EXTS:
            fd, tmp_png = tempfile.mkstemp(prefix="invoice_pdf_", suffix=".png", dir=os.path.dirname(abs_path) or None)
            os.close(fd)
            try:
                render_pdf_first_page_to_png(abs_path, tmp_png)
                image_path = tmp_png
            except PdfRenderError as exc:
                if tmp_png and os.path.isfile(tmp_png):
                    try:
                        os.remove(tmp_png)
                    except OSError:
                        pass
                result = build_result_shell(
                    ok=False,
                    error_code="pdf_render_failed",
                    error_message=str(exc),
                    verify_mode_applied=resolve_verify_mode(verify_mode, None),
                )
                return json.dumps(result, ensure_ascii=False)

        try:
            mode_default = await resolve_default_verify_mode()
            mode = resolve_verify_mode(verify_mode, mode_default)
            chain = await resolve_invoice_vision_chain()
            data_url = image_path_to_data_url(image_path)

            async def _vision(model: str, url: str, prompt: str) -> str:
                return await invoke_vision_json(model=model, image_data_url=url, prompt=prompt)

            result = await run_invoice_recognition(
                image_path=image_path,
                region=(region or "auto").strip().lower() or "auto",
                verify_mode=mode,
                vision_invoke=_vision,
                chain=chain,
                data_url=data_url,
            )
        finally:
            if tmp_png and os.path.isfile(tmp_png):
                try:
                    os.remove(tmp_png)
                except OSError:
                    pass

        # 元数据标记留给 runner；从对外 JSON 去掉内部键
        secondary = bool(result.pop("_secondary_triggered", False))
        result["secondary_triggered"] = secondary
        return json.dumps(result, ensure_ascii=False)
    except Exception as exc:  # noqa: BLE001
        logger.warning("recognize_invoice failed: %s", exc, exc_info=True)
        result = build_result_shell(
            ok=False,
            error_code="all_models_failed",
            error_message="发票识别失败",
            verify_mode_applied=resolve_verify_mode(verify_mode, None),
        )
        return json.dumps(result, ensure_ascii=False)
