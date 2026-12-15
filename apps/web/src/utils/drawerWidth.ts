/**
 * 后台详情抽屉的共享宽度记忆键。
 *
 * 「对话内容」「用户反馈」「黄金集 · 样本详情」三处右侧抽屉共用同一个宽度：
 * 首开默认半屏，任一处拖宽后写回同一个 localStorage 键，其余两处打开时读取同值，
 * 保证三者在视觉宽度上统一。权限配置等非对话式抽屉仍使用各自的 storageKey。
 */
export const CONVERSATION_DRAWER_WIDTH_KEY = 'dsh:conversationDrawerWidth'

/** 抽屉最小宽度，与对话内容抽屉的拖拽下限保持一致。 */
export const CONVERSATION_DRAWER_MIN_WIDTH = 420
