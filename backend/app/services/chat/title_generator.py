"""Smart title generation for chat sessions.

使用 LLM 基于对话内容生成简洁、准确的标题。
"""

from __future__ import annotations

from typing import List, Dict


def generate_title_prompt(messages: List[Dict[str, str]], max_messages: int = 3) -> str:
    """构建标题生成的 prompt。
    
    Args:
        messages: 对话消息列表
        max_messages: 最多使用前 N 条消息生成标题
    
    Returns:
        标题生成 prompt
    """
    # 只使用前几轮对话
    recent = messages[:max_messages * 2]  # user + assistant 成对
    
    conversation_text = []
    for msg in recent:
        role = msg.get("role", "")
        content = msg.get("content", "")[:200]  # 截取前 200 字符
        
        if role == "user":
            conversation_text.append(f"用户: {content}")
        elif role == "assistant":
            conversation_text.append(f"AI: {content}")
    
    context = "\n".join(conversation_text)
    
    return f"""请为以下对话生成一个简洁、准确的标题（不超过 20 个字）。

对话内容：
{context}

要求：
1. 标题应准确概括对话主题
2. 使用用户的核心关键词
3. 不超过 20 个字
4. 不要使用引号或标点符号
5. 直接返回标题文本，不要其他内容

标题："""


def should_generate_title(session_title: str | None, message_count: int) -> bool:
    """判断是否需要生成标题。
    
    Args:
        session_title: 当前会话标题
        message_count: 消息数量
    
    Returns:
        是否需要生成标题
    """
    # 已有标题且不是默认标题，不需要重新生成
    if session_title and session_title not in ("新对话", ""):
        return False
    
    # 至少有 2 条消息（一轮对话）再生成标题
    return message_count >= 2
