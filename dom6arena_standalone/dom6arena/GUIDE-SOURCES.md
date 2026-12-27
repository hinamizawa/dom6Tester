# 独立军谱与万物图鉴的数据来源

## 独立军谱

[TerwalEast/dom6tester 于 2026-12-25 的版本](https://github.com/TerwalEast/dom6tester/tree/7c7ebabf3f2a30dd15aef829a1fc32550870564d8f92df1c2f3c47097481864d) 提供了原版 6.40 的独立军生成资料. 随附的 `desktop_web/independent.json` 保留其 221 个基本条目和 49 个附加条目. `desktop_web/independent_rules.js`, `desktop_web/independent_scout.js` 和 `../tests/test_independent_rules.js` 改编自该版本的规则, 线索比对和测试. `muster.py` 采用其 `arena/independent.py` 中的模板编号和装备分配约定.

原始生成权重只描述开局条件. 线索匹配顺序也会受到地形变化, 战损, 事件和模组影响. 第 5 至第 95 百分位来自人数模型. 同一兵种的不同分队可分别调整. 调整后只补充可识别记录之外的差额, 保留已知指挥官和士兵的原始命令, 个人状态和编队. 明确选择无将时保留士兵, 不再自动提拔士兵. 固定装备采用原版编号, 可能出现的随机装备和随机路径不自动发放.

## 万物图鉴

程序仅读取本机 [dom6inspector](https://github.com/larzm42/dom6inspector) 资料. 可以设置 `DOM6INSPECTOR` 指向该项目根目录, 或者将它放在本项目旁边. 本次核对的 Inspector 版本为 [6.37, 68904be9](https://github.com/larzm42/dom6inspector/tree/68904be9da4a683e93ceff6ae457d430be2e43dd). 单位, 法术, 物品, 武器, 护甲和魔法地点来自 `gamedata` 中的原版表格. 武器和法术效果按记录号链接, 护甲防护按部位列示. 招募名单及金币估价沿用本项目随附的表格和 `recruitment_cost.py`. 随机路径位掩码和含装备资源估算参照 Inspector 的 `scripts/DMI/MUnit.js`. 原版图像仅按本机 Inspector 的编号和地点图号加载, 本项目不包含这些图片. 同一编号在模组和其他版本中可能对应不同属性.

地点地形位来自 Inspector 的 `gamedata/site_terrain_types.csv`. 产出筛选采用原版地点表的正值. 锻造估价参照 `scripts/DMI/MItem.js`, 按主副系等级分别取基础费用, 乘以各自的 `1 + itemcost / 100` 后逐系取整. 未识别的等级不估价. 不含锻造者修正. 图鉴中的回合法术只匹配所选国文件中的编号, 不用科研等级反推法术表.

“刷新本地图鉴”只重建个人数据目录 `~/Dom6TesterData/Reference/field-guide.json.gz` 中的快照. 程序先检查六张主表, 编号, 记录数量和装备引用, 写入临时文件, 重新读取并验证校验值后替换. 资料清单记录表格 SHA-256 和 Inspector 版本. 如设置了有效的游戏路径, 也会单独记录游戏程序的 SHA-256. 游戏程序的校验值不改变参考数据版本. 不联网, 不更改存档, 命令, 模组, Inspector 或游戏程序. 无本机 Inspector 或有效快照时使用随附的部分资料, 保留其余战场操作.
