"""runtime 错误类型。"""


class WorkflowPluginError(RuntimeError):
    """流程插件运行时错误。"""


class PluginNotFoundError(WorkflowPluginError):
    """未注册或未激活的插件。"""
