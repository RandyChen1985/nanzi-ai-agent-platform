import type { Message } from "@/types/embedChat";

/**
 * 尝试对最近一条包含 ECharts 图表块的智能体消息做本地秒级重绘（改图类型 / 标红）。
 * 命中时直接原地修改目标消息并追加一轮本地用户/助手回执消息，返回 true；未命中返回 false。
 */
export function applyLocalChartOptionPatch(messages: Message[], userText: string): boolean {
  const q = userText.toLowerCase().trim();
  let newType: "line" | "bar" | "pie" | null = null;
  if (/改(成|为)折线图/.test(q) || /换成折线/.test(q)) {
    newType = "line";
  } else if (/改(成|为)柱状图/.test(q) || /换成柱状/.test(q)) {
    newType = "bar";
  } else if (/改(成|为)饼图/.test(q) || /换成饼图/.test(q)) {
    newType = "pie";
  }

  const isRedPatch = /标红/.test(q);

  if (!newType && !isRedPatch) {
    return false;
  }

  // Find the last agent message with a chart block
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (!msg) continue;
    if (msg.role === "agent" && msg.content) {
      const chartRegex = /(<chart>([\s\S]*?)<\/chart>)|(```(?:chart|echarts)\s*([\s\S]*?)```)/gi;
      const match = chartRegex.exec(msg.content);
      if (match) {
        const fullMatch = match[0];
        const jsonContent = (match[2] || match[4] || "").trim();
        if (!jsonContent) continue;
        try {
          const option = JSON.parse(jsonContent);
          if (option.series) {
            if (newType) {
              if (Array.isArray(option.series)) {
                option.series = option.series.map((s: any) => ({ ...s, type: newType }));
              } else if (typeof option.series === "object") {
                option.series.type = newType;
              }
              if (newType === "pie") {
                delete option.xAxis;
                delete option.yAxis;
              }
            }
            if (isRedPatch) {
              if (Array.isArray(option.series)) {
                option.series = option.series.map((s: any) => ({
                  ...s,
                  itemStyle: { ...s.itemStyle, color: "#ef4444" },
                }));
              } else if (typeof option.series === "object") {
                option.series.itemStyle = { ...option.series.itemStyle, color: "#ef4444" };
              }
            }

            const updatedJson = JSON.stringify(option, null, 2);
            const updatedMatch = match[1]
              ? `<chart>\n${updatedJson}\n</chart>`
              : `\`\`\`chart\n${updatedJson}\n\`\`\``;

            msg.content = msg.content.replace(fullMatch, updatedMatch);
            messages.push({
              id: Date.now(),
              role: "user",
              content: userText,
              timestamp: new Date().toISOString(),
            });
            messages.push({
              id: Date.now() + 1,
              role: "agent",
              content: `已为您本地秒级重绘图表，将图表形式调整为：${
                newType === "line"
                  ? "折线图"
                  : newType === "bar"
                    ? "柱状图"
                    : newType === "pie"
                      ? "饼图"
                      : "标红调整"
              }。`,
              timestamp: new Date().toISOString(),
            });
            return true;
          }
        } catch (err) {
          console.error("Failed to parse or patch ECharts option locally:", err);
        }
      }
    }
  }
  return false;
}
