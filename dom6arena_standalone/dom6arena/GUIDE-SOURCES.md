# 独立军谱与万物图鉴的数据来源

## 战役工具与世界效果

回合命令、自建军、全球结界、世界情报与地图统计的参考版本为 [TerwalEast/dom6tester fad66b7b](https://github.com/TerwalEast/dom6tester/tree/fad66b7b8f365148305355481ed86526e426d49f629bb1fbc2dfa709cb28801f). `world_records.py`, `world_intel.py`, `world_effects.py` 与 `field_effects.py` 改编其国家表、统计、结界、王座和回放读取逻辑, 使用本地连续记录验证、人物状态、战役分支与警告机制. UI 直接使用本项目的回合、档案、地图和配置接口.

Windows 6.40 的国家回合格式字为 641. 王座效果以该版本每项 312 字节的地点表为准, 以第 1, 13 和 192 号地点交叉定位, 核对 74 个王座的编号与名称后只保留 30 个编号的 1000 至 1099 类有符号数值效果. 国家固有效果另从测试局准备回合读取. 活动 Mod 可改变地点或法术属性. 结界分类沿用上游按效果编号筛选的方法, 单次回放核对不代表所有结界组合已实测.

## 资料关联与核对

图鉴使用 Inspector 的 `attributes_by_spell.csv` 第 278 类国家限制与 `effects_spells.csv` 中明确指向兵种的效果参数, 追踪后续效果并阻止重复引用. 随机道系概率按 BaseU 的 mask、nbr、rand 和 link 逐次计算. 地点基本宝石和宣称后宝石按 MSite 中的两组字段分别显示. 战斗祝福按本项目 6.40 王座表列出. 这些数据不覆盖本局角色记录和国家神术表.

## 独立军谱

[TerwalEast/dom6tester 于 2026-12-25 的版本](https://github.com/TerwalEast/dom6tester/tree/7c7ebabf3f2a30dd15aef829a1fc32550870564d8f92df1c2f3c47097481864d) 提供了原版 6.40 的独立军生成资料. 随附的 `desktop_web/independent.json` 保留其 221 个基本条目和 49 个附加条目. `desktop_web/independent_rules.js`, `desktop_web/independent_scout.js` 和 `../tests/test_independent_rules.js` 改编自该版本的规则, 线索比对和测试. `muster.py` 采用其 `arena/independent.py` 中的模板编号和装备分配约定.

原始生成权重只描述开局条件. 线索匹配顺序也会受到地形变化, 战损, 事件和模组影响. 第 5 至第 95 百分位来自人数模型. 同一兵种的不同分队可分别调整. 调整后只补充可识别记录之外的差额, 保留已知指挥官和士兵的原始命令, 个人状态和编队. 明确选择无将时保留士兵, 不再自动提拔士兵. 固定装备采用原版编号, 可能出现的随机装备和随机路径不自动发放.

## 围城资料

规则参照 Dominions 6 手册第 25–26、41、52、71–72 页和 Mod 手册第 26、46–47 页. 舍入、命令筛选、要塞基础值与守卫编制按 Windows 6.40 核对. [兵种计算](siege_stats.py) 使用随附的 `units.csv` 和可识别的 Mod 指令. [守卫计算](fort_guards.py) 使用 6.40 的国家与要塞参数, 对照 Inspector 6.37 的 `attributes_by_nation` 表. 计算器无需另装 Inspector. 图鉴则使用当前图鉴资料表中的原版数值.

破墙力和修墙力以十分之一点为单位合计. 先算力量平方, 飞行时翻倍. 破墙基础值按平方值除以 100, 修墙基础值按修正后的平方值除以 200, 各自取最近的十分之一点, 基础值至少 0.1. 无心智者修墙先将平方值除以 8, 其他单位按无手动物、无纪律分别减半, 每步按引擎规则取整. 再分别加上 `siegebonus` 和一半的 `castledef`. 装备、经验、部分伤势和坐骑飞行能力计入可识别的回合个体. 年龄、特殊能力、环境、法术及未支持的模组指令仍可能造成偏差.

普通部队的有效飞行取决于所在省份和坐骑. 传送按战略飞行计算. 水下普通飞行须同时具备天生飞行和两栖或水生属性, 仅有劣等两栖或飞行装备不够. 自动守卫按兵种模型另算. 估算已计入可识别的装备增大体型、胸伤和个人无心智效果, 风暴等特殊环境还需核对.

[城墙读取](fort_walls.py) 要求国家回合中有唯一的当前省份记录, 地图坐标与原始地形匹配, 城内外控制方可识别. 零值还要求本国对应省份的英文破墙通知. 可识别的法术记录只能证明存在. Iron Walls 增加 2000 上限, Enchanted Walls 增加 100. Ice Walls 和特殊冰墙上限随实际寒冷值变化, 需要人工核对. [军队估算](siege.py) 通过指挥官及小队关联检查围城阶段的命令条件. 实际结算前命令可以改变. 特殊守军、当地征募或资料不足时请核实守卫编制. 城墙读数、通知、实测差值和基于名单的预测各有独立来源.

## 万物图鉴

社区版 Dom6Tester OneAge 的 [arena_capitals.json](arena_capitals.json) 补充首都招募与后续解锁. 已对照 Inspector 6.37 的 [MNation.js](https://github.com/larzm42/dom6inspector/blob/68904be9da4a683e93ceff6ae457d430be2e43dd/scripts/DMI/MNation.js#L237), 用国家属性 52、100、25 和 631 对应的地点查询 MagicSites, 按国家与指挥官或士兵身份剔除常规招募条目. 100 国共 407 条开局首都招募, 另 5 条后续解锁均属 EA Ubar. 标签仅说明原版地点名单, 不推断当前回合、地形、模组与解锁条件. 已缓存的旧图鉴在内存中补入这些名单, 不覆盖原快照.

程序仅读取本机 [dom6inspector](https://github.com/larzm42/dom6inspector) 资料. 可以设置 `DOM6INSPECTOR` 指向该项目根目录, 或者将它放在本项目旁边. 本次核对的 Inspector 版本为 [6.37, 68904be9](https://github.com/larzm42/dom6inspector/tree/68904be9da4a683e93ceff6ae457d430be2e43dd). 单位, 法术, 物品, 武器, 护甲和魔法地点来自 `gamedata` 中的原版表格. 武器和法术效果按记录号链接, 护甲防护按部位列示. 招募名单及金币估价沿用本项目随附的表格和 `recruitment_cost.py`. 随机路径位掩码和含装备资源估算参照 Inspector 的 `scripts/DMI/MUnit.js`. 原版图像仅按本机 Inspector 的编号和地点图号加载, 本项目不包含这些图片. 同一编号在模组和其他版本中可能对应不同属性.

地点地形位来自 Inspector 的 `gamedata/site_terrain_types.csv`. 产出筛选采用原版地点表的正值. 锻造估价参照 `scripts/DMI/MItem.js`, 按主副系等级分别取基础费用, 乘以各自的 `1 + itemcost / 100` 后逐系取整. 未识别的等级不估价. 不含锻造者修正. 图鉴中的回合法术只匹配所选国文件中的编号, 不用科研等级反推法术表.

“刷新本地图鉴”只重建个人数据目录 `~/Dom6TesterData/Reference/field-guide.json.gz` 中的快照. 程序先检查六张主表, 编号, 记录数量和装备引用, 写入临时文件, 重新读取并验证校验值后替换. 资料清单记录表格 SHA-256 和 Inspector 版本. 如设置了有效的游戏路径, 也会单独记录游戏程序的 SHA-256. 游戏程序的校验值不改变参考数据版本. 不联网, 不更改存档, 命令, 模组, Inspector 或游戏程序. 无本机 Inspector 或有效快照时使用随附的部分资料, 保留其余战场操作.
