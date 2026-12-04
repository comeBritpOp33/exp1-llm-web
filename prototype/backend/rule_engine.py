"""rule_engine.py -- 无大模型时的规则引擎（零配置可用）。

只做三件事：把问题归类、给出一条可执行的建议、说明当前是离线模式。
不假装成模型输出：所有回复都带 source=rule 的标记，由主程序返回给前端。
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

# 知识点索引（导师对话用）
KNOWLEDGE: Dict[str, Dict[str, str]] = {
    "k_conv": {
        "title": "收敛",
        "summary": "迭代序列越来越靠近某个固定值，就叫收敛；对动画曲线来说，"
                   "就是每一帧的偏差都比上一帧小，最后稳定在目标位置。",
    },
    "k_grad": {
        "title": "梯度下降",
        "summary": "沿着目标函数下降最快的方向挪一小步，反复挪，直到损失不再明显下降。",
    },
    "k_overfit": {
        "title": "过拟合",
        "summary": "模型把训练样本的噪声也记住了，训练集分数很高，换一批数据就掉下来。",
    },
}

# 自由问答的关键词规则：命中即给对应建议，未命中给通用引导
RULES: List[tuple] = [
    (r"收敛", "把“偏差随迭代次数的变化”画成一张表：若每一步都在变小，就是收敛；"
              "若来回震荡，先减半步长再看。动画里可以把目标位置当作不动点，"
              "每帧用上一次的位置去逼近它。"),
    (r"梯度|下降", "先写清楚要最小化的量，再确认更新方向与它相反；步长过大发散、过小太慢，"
                   "可以先画损失曲线再调。"),
    (r"过拟合", "把数据切成训练/验证两份，看两边分数差距；差距大就加正则或减参数。"),
    (r"怎么用|使用方法|入口", "打开左侧知识点列表选一个知识点，进入导师对话；"
                              "想自由提问，点右上角“自由问答”。"),
    (r"规划|计划|安排", "建议按“先跑通、再补数据、最后调参”三步走，每一步都留下可复现的命令与结果。"),
]


def match_knowledge(question: str) -> Optional[Dict[str, str]]:
    q = question or ""
    for key, item in KNOWLEDGE.items():
        if item["title"] in q:
            return item
    return None


def rule_reply(message: str) -> str:
    """返回一条规则引擎回复；始终带离线标记，避免被误读成模型输出。"""
    text = (message or "").strip()
    for pattern, answer in RULES:
        if re.search(pattern, text):
            return answer + "（离线规则模式：未配置大模型，以上由规则库给出）"
    return ("当前处于离线规则模式：未配置大模型 Key，我只能回答内置的几类问题。"
            "可以问我“收敛”“梯度下降”“过拟合”，或直接说“怎么用”。")
