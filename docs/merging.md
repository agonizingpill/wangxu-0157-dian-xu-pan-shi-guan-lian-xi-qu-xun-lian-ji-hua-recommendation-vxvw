# 卡片合档

石青这类训练者带着正卡与副卡到前台续卡。两张卡都以本人的 训练者难度目标
记录保存；凭本人核准的两个卡号合档，不按同名匹配。

| 操作 | 角色 | 说明 |
|---|---|---|
| `preview-merge` | viewer 及以上 | 列出两张卡各自的难度范围与推荐沿用的那档 |
| `merge-cards` | operator, admin | 确认合档；同一对卡重复提交返回原记录 |
| `list-merges` | viewer 及以上 | 分页查看合档记录 |
| `history-merges` | operator, admin | 合档记录版次 |

请求体使用 `primary_id` 与 `secondary_id`（也可写 `card_a` / `card_b`），
可带 `day` 限定当天统计，带 `retain`（`primary` 或 `secondary`）指定沿用哪张卡。
不带 `retain` 时馆里推荐沿用她当天完攀最多的一档；仍相同时取等级上限更高的一档。

一次续卡只沿用一张卡的难度范围，不是两张卡区间的并集。合档结果里的
`min_grade` / `max_grade` / `grades` 是本次可练的等级，`unavailable_grades`
是两张卡原有但不进入本次候选的等级，`cards` 保留两张卡各自原来的区间与
`completed` 计数。

合档后：

- `recent-completed` 与 `recommend-practice` 按 训练者组-路线-日期 读取，
  两张卡同一条路线只算一次；晚到的副卡回执实时进入同一档。
- `list-practice` / `recent-completed` 用同一个 `member_id` 筛选即可看到两卡的
  回执；`list-members` 的 `account_id`、`merged`、`merged_with` 说明档归属。
- 同名但未合档的会员成绩不会进入这一档；合档只凭本人核准的两个卡号。
- `revise-goals` 改写整档的唯一窗口，两张卡与合档记录同步更新。
- 同一对卡重试（可交换正副顺序）返回原合档记录，不新增记录，也不覆盖合档后
  补登的完攀回执；换 `retain` 重试返回 `duplicate`。

前台确认与查询共用进程内的 SQLite 连接池，并把提交的 `synchronous` 设为
`NORMAL`：WAL 已保证崩溃后可读，fsync 交给检查点。`storage` 后台任务定期
快照时会先做一次被动检查点。

前台从确认到查见结果的本地调用预算为 25 毫秒；`tests/test_merges.py` 覆盖
五对卡的确认与查询耗时。
