---
version: 1
slug: "web-src-pages-meetingspage-vue"
primary_target: "web/src/pages/MeetingsPage.vue"
related_targets: ["web/src/features/meetings/MeetingInsights.vue"]
---

# 会议记录

模式 Operate，兼顾长文阅读。项目负责人在电脑前记录讨论，整理发言、行动项，核实后导入项目。

## Direction contract

THESIS 让发言原文始终占据视线中心。准备、记录、处理各有独立地址，历史记录按需打开。

OWN-WORLD 继承看板语义令牌、系统字体和品牌色。低对比侧栏配实色阅读面，时间列与发言人对齐。播放时高亮对应发言。

STORY 选择输入源，边录边标记，结束后在原文、参会人分析、会议纪要间切换。材料导入以及原话回听在同一个工作区完成。

FIRST VIEWPORT 准备页聚焦会议名称和麦克风。记录、处理页左侧约 300 像素安放操作，右侧铺开转录文字。窄屏优先保留阅读宽度。历史抽屉可随时关闭。

FORM 1，用户指定双栏阅读布局，seed key user-pinned-meetings。沿用现有产品视觉与共享组件，代码实现。

FINISH unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
