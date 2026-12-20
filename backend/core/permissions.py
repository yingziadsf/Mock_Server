"""权限定义：全系统唯一的权限字典。

权限编码采用「资源:动作」两段式（如 rule:delete），
后端 API 校验与前端 PERMISSIONS 常量（Users.vue）共用同一套编码，
两侧必须保持一致。

直接权限与角色权限共用本字典；超级管理员（默认 admin 账号）拥有全部权限，
防止权限系统把自己锁死；但 terminal:use 等高危码须显式授予（含 admin），
见 core/auth.py 的 NO_AUTO_GRANT。
"""
from typing import Dict

PERMISSIONS: Dict[str, str] = {
    "log:delete": "删除请求日志",
    "rule:delete": "删除规则",
    "rule:update": "修改规则",
    "user:create": "新增用户",
    "user:update": "修改用户",
    "user:delete": "删除用户",
    "system:manage": "系统设置与包管理",
    # Web 终端（仿 Xshell）：高危能力——真实 SSH shell 通道，不经脚本沙箱。
    # 不自动播种给任何账号（含内置管理员角色 / 超管 admin）：须由 admin 在
    # 「用户管理」中给自己或他人显式添加后方可使用（core.auth.NO_AUTO_GRANT）。
    "terminal:use": "使用 Web 终端",
}
