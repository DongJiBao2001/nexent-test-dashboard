# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Reviewed descriptions of missing acceptance work in the November 23 batch."""

REVIEWED_BATCH = 'deployment-2026-11-23T032234.569315+0000-0ca8fbdb'
TRAJECTORY_REVISION = '3bcd558ac9b187bf2ee8c84a113bb01f3fcc49fe'

# The batch plan hashes match the full Case contracts at these revisions,
# including the source.blocked_reason field. Publish the reviewed descriptions only.
REVIEWED_REASONS = {
    'CHAT-TRAJECTORY-CAPTURE-D3-001': (
        '649866cde783b9ba0b2a301b65eea4497c260ee4',
        '4925cfce2385a25450d49e9f8ff097a7cb097e670eddb0e5cdca80252b3b3a3f',
        '已有执行绑定和部分脚本；真实 PostgreSQL 的表结构、序列和会话数据对账，以及后端跨进程环境初始化尚未验证，集成验收暂缓。'),
    'CHAT-TRAJECTORY-JOURNEY-D4-001': (
        '666a3a2109a75b82e0190ec9788ad7184db48c2c',
        '9989bb2e12fc4899a6e5a4dc43fd367c6da6a9d1c438d125a58f18c638f2d7bf',
        '已有浏览器执行绑定和部分脚本；慢响应、可用性、SU、语言、键盘操作和资源量等断言未补齐，正式浏览器验收暂缓。'),
    'CHAT-TRAJECTORY-DEPLOYMENT-D5-001': (
        TRAJECTORY_REVISION, '8e4ed03da13f2fbe90a60722d3bead5a35b8d373cb47cf69edb4b7b1ceda1ccc',
        '缺少可实际重建容器、验证独立挂载和双实例共享卷的验收环境，部署验证脚本与执行绑定未补齐。'),
    'CHAT-TRAJECTORY-ISOLATION-D5-001': (
        TRAJECTORY_REVISION, '55c070a7b0fae8e79239f76975f694b3829d36b0a1aaba129664dab360265c46',
        '缺少基于真实 PostgreSQL 验证管理员、普通创建者和租户范围外访问的隔离脚本及执行绑定，权限隔离验收暂缓。'),
    'CHAT-TRAJECTORY-LOAD-D5-001': (
        TRAJECTORY_REVISION, '515f96f667a12e4f0db59dad0e63265343e87cacdcd0fd93a262fea6ab8e01de',
        '缺少并发采集与查询的企业级负载脚本和执行绑定；已有的合成数据基线不足以覆盖目标并发场景。'),
    'CHAT-TRAJECTORY-REAL-MODEL-D3-001': (
        TRAJECTORY_REVISION, 'da15d9e6facb4d8f0c2b4c4b37ce9fd6ee15765d031445cad4dc8423aeb44a3b',
        '缺少使用真实模型供应商做轨迹采集验收的固定脚本和执行绑定，真实模型验收暂缓。'),
    'CHAT-TRAJECTORY-RETENTION-D5-001': (
        TRAJECTORY_REVISION, '0813a1cca4eb94f3f3ad9fe661f2cd05932dbabe820aa51eeb11b568d948d477',
        '用例尚未覆盖真实 PostgreSQL 会话对账、清理定时器启动和唤醒，以及会话删除后的队列交接与重试，缺少完整执行绑定。'),
    'CHAT-TRAJECTORY-TRACE-LOOKUP-D2-001': (
        TRAJECTORY_REVISION, 'd5c09245d2aa1da058b45ab4a048fcccc43605bb3b948003f15b0c879c7705f9',
        '缺少基于真实 PostgreSQL 的会话轨迹查询固定脚本和执行绑定；已有的 HTTP 与文件断言只覆盖部分场景。'),
}


def reviewed_block_reason(batch, case_id, contract_hash, revision):
    entry = REVIEWED_REASONS.get(case_id)
    if batch != REVIEWED_BATCH or not entry or (revision, contract_hash) != (entry[0], 'sha256:' + entry[1]):
        return None
    return entry[2], {'path': f'test-e2e/cases/{case_id}/case.yaml', 'commit': revision, 'contract_hash': contract_hash}
