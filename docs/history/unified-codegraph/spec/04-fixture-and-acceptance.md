# 04 · 可直接核对的固定样本与验收矩阵

## 1. 文件与数据

[DemoGame](../../../../tests/fixtures/unified-codegraph/DemoGame/README.md) 为包内真实 TS 文件样本，不是 AronaClicker 源码，不要求运行 TS 编译器。[graph-create.json](../../../../tests/fixtures/unified-codegraph/graph-create.json) 为真实 U04/U09 输入（16 op，revision=0）。复制 DemoGame 到临时根并创建独立新库，登记 project_id=demo；再登记 demo2 验证隔离。使用实际 JSON 通过业务入口及 stdio 建图，不能直接 SQL seed 来代替事务验收。fixture 中 `commitCopy` 返回新副本值，`canPurchase` 只判断资格，`serializeGameSave` 只序列化文本。没有磁盘持久化、实际扣费、完整游戏 Registry 或运行重建。不可将目标能力写成现行事实。

文件内容在包内，不另复制。大文件 `src/ui/large-controller.ts` 的 openPaymentEditor 仅出现一次（3500行），updateView 两次，包含4500+字符单行。`ignored/secret.txt` 被 .gitignore 排除；干净 checkout 中可在临时样本根创建这个探针文件；`src/other/payment.ts` 与 ui 同 basename。测试动态构造空文件、UTF-8 BOM、非法编码、二进制、大文件、权限拒绝及链接逃逸（平台允许时），避免将这些内容误放进正式样本。

## 2. 固定图

```text
Content
  PaymentOptionDef
Authoring
  Working Copy
    PackWorkingCopy
    Definition Editing [alias 保存: 作者提交副本]
Authoring UI
  Payment Editor [alias 支付: 作者配置]
Game Runtime
  Spot Purchase [alias 支付: 购买资格]
  Game Save [alias 保存: 玩家进度序列化]
```

`PaymentOptionDef` 也有 alias 支付（数据合同）；三者为不同概念，别名共享是正常语义。固定图包含11节点（5 Module，6 Concept）、5横向边、11源码映射；与 JSON 样本对应。alias 数组不另存记录。`world.ts` 同时服务 PaymentOptionDef/Spot Purchase；working-copy.ts 同时服务 PackWorkingCopy/Definition Editing。节点默认未复核。

## 3. 端到端序列（必须从真实服务执行）

| 序号 | 操作 | 可观察结果 |
|---|---|---|
| A | graph_project(workspace_path=真实子目录) | 确认 demo，顶层 Module 列表为空，revision=0，未扫描文件 |
| B | graph_edit(JSON 加 preview=true) | 差异、committed=false，图不变 |
| C | 直接 graph_edit(JSON，revision=0) | 一次提交 revision=1；无需先预览，重启后仍可查到 4 个顶层 Module |
| D | search 支付 match=names | 三个不同精确 alias 候选，ambiguous_terms=[支付:3]，各自 note |
| E | search 保存 match=names | Definition Editing 与 Game Save，ambiguous_terms=[保存:2]；不返回伪造术语对象 |
| F | search 保存 under=Authoring | 只返回 Definition Editing；该范围不歧义 |
| G | search [支付,保存] | 两个词各自歧义计数，不把不同词组当同义；稳定分页 |
| H | search commitCopy / match=all vs names | all 由符号命中 PackWorkingCopy/Definition Editing；names 不因符号命中 |
| I | inspect Payment Editor | 一次取得两依赖、邻居摘要、相关运行资格、两条文件入口；不读磁盘 |
| J | inspect Working Copy children | 仅两个直接概念；不递归 |
| K | read large-controller.ts symbol=openPaymentEditor | 3500行附近；updateView 多命中，不猜；missing 明确失败 |
| L | update Definition Editing.aliases（修改 保存 note） | 只改 Node 一处，search 与 card 下次读取一致；revision+1 |
| M | rename Definition Editing -> Author Definition Editing | 原 alias、边、映射、内部键不变；新名可查；旧名未自动收录 |
| N | 创建规范化同名或撞自身 alias | 拒绝；另项目可同名；前半批有效操作随失败回滚 |
| O | move Working Copy 到 Content；试图 Content 移到其后代 | 整棵子树移动，循环拒绝；关系/文件保持 |
| P | review PaymentOptionDef 与 Spot Purchase | 每个映射独立基线；review 是声明，非正确性证明 |
| Q | 改 world.ts 内容后尽可能恢复 mtime | 两者 changed；仅 mtime 改动 unchanged；health 不写 DB |
| R | 只 review PaymentOptionDef | 其基线更新；Spot Purchase 仍 changed；再改 alias.note 清空语义复核时间 |
| S | 外部删除/移名 large-controller.ts | 图保留旧 path，health missing；原子 unmap+map 新路径；不继承旧基线 |
| T | delete Game Save | 仅图和其 alias/边/映射删除；保存命中变一条，实际 save.ts 保持 |
| U | delete 非叶不递归；显式递归并核对预览 | 非叶默认拒绝；影响完整列出；其他子树/源码不变 |
| V | 两客户端读同 revision，直接提交两次真实修改 | 首次成功、第二次冲突；重新读后可提交；无强制 plan |
| W | 无图映射文件读、跨项目、非法路径、忽略、链接 | 未映射合法路径可读；其余越界拒绝，不能自动换项目 |
| X | 将旧 glossary.toml / project.toml 放入根后再修改 | 新图和查询无变化；仅按普通文件读取；无同步、无导入 |

补充质量：给一个 alias 精确命中与另一个正式名精确相同的节点（两正式名仍唯一）；应报告两个候选且正式名排前，不能让搜索默选。将同词 alias.note 清空后 quality 只提示缺语境而非错误；歧义本身不要求消除。分页 `limit=1` 验证歧义计数覆盖全查询范围；变 revision 后续页拒绝。测试5k节点/20k映射边界可用较小注入预算触发，不需要大规模生产建图。

## 4. 真实消费者和测量

MCP 使用实际 SDK stdio，tools/list 正好六个，不出现 target=terms、graph_help、旧 profile 或 UUID 参数。UI 使用真实浏览器，按 U10 的流程证明同一词汇搜索、正式名卡片、alias 编辑、源码、关系、复核与两端竞争状态。普通图读取不读文件；源码读取不写任何 DB；health 显式读文件但不修改；文件路径/源码查询 live。除显式图修改/项目管理外，数据库业务行与 revision 不变。

测量真实调用数、工具 schema 字节、响应字节、实际查找路径及符号，复用旧 verification/evaluate_progressive_interface.py 的 SDK 思想，改为新版实际用例，不维护旧协议运行对照。已知节点名 inspect+read 两次；术语 search+inspect+read 三次（必要的消歧、分页或额外邻居另记）；普通 edit 读 revision 后一次提交。记录实际结果，不估算模型 token 或虚构节省。用 spec05/06 的知识探针验证图内容，不以词汇或节点数量为成功指标。验收未运行的真实环境标记未验证，不声称成功。
