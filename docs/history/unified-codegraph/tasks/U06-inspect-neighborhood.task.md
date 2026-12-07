# U06 · 工程概念卡片与直接邻域浏览

状态：已完成｜前置：U03｜共同合同：`../spec/03-mcp-contract.md` §2、4；`../spec/05-semantic-content-design.md`

## 1. 目标

一次检查 `Payment Editor` 就能获得摘要、归属、直接依赖与相邻概念的摘要、被使用关系、文件路径/角色/符号/阅读理由。查看 Authoring 首先得到子模块及其摘要。项目根、目标卡片及必要的一跳邻居是日常调查的主要入口；已知正式名称可以直接打开，不强制从根逐层查找。

调查 `progressive_read.py:inspect`、`_key_neighbors`、`_traverse_view`、`semantic_map.py:context/traverse`、原 Simple 结构/卡片测试。旧 card 把关键邻居混合后需多次查询 files 的行为退出。不再为默认卡片设计边权重、选集评分、重复 completeness 元数据或通用多跳引擎。DFS 是内容设计示例的阅读顺序，而非本 Task 的运行时能力。

## 2. 读面实体（不存新表）

```text
node_card = Node + parent/ancestors + children page
          + direct depends_on / used_by / related_to pages
          + Concept.sources page + reviewed_at

child = name + type + summary + has_children
neighbor = name + type + summary + relation note
source = path + roles + symbols + note
```

`view=card` 按组默认8条，可显式 limit 到20；直接依赖不跨两跳。每条关系投影真实方向（由组名确定）与 note，附邻居保存的 summary；不返回邻居的完整卡片。子项只含节点身份、摘要和是否有直接孩子。文件映射直接返回 path/roles/symbols/note，Module 无文件字段。more 仅说明未返回组（total,returned）；没有更多则空对象。默认不读文件，不判断路径当前是否存在，`source_status:not_checked`。所有投影从同次图读事务生成，不复制持久化图，不缓存另一份知识。

以 DemoGame 为例：

```text
Payment Editor
  接收 PaymentOptionDef[]，序列化并委派给 changeDefinition；不执行购买。
  belongs to: Authoring UI
  depends_on:
    Definition Editing — 将路径和文本交给 commitCopy；不自行解析定义。
      note: 文件变更入口
    PaymentOptionDef — 描述一种支付方式，多个方案 OR，方案内部费用 AND。
      note: 费用数据合同
  related_to:
    Spot Purchase — 根据资源查询判断购买资格，不扣费。
      note: 同一支付合同的运行判断消费者
  files: src/ui/payment.ts / implementation / editPayment / 表单提交
```

卡片的 aliases 返回完整对象数组 `{text,note?}`；不是独立 terms 引用。用户可以直接用命中词发起同一 search。节点正文与关系注记来自图谱维护者，服务不得在读取时调用模型生成摘要、解析源码推导关系或自行声称未验证的机制存在。详细写法见 spec 05。

## 3. 操作和生命周期

| 请求 | 输出边界 |
|---|---|
| graph_project | 顶层 Module 名称及摘要、项目身份 |
| inspect(name) | 当前一节点的工程卡片，带一跳邻居摘要 |
| inspect(name,view=children) | 直接孩子，parent/summary/has_children，分页 |
| inspect(name,view=relations) | 仅直接横向关系列表及方向、邻居摘要、note |
| inspect(name,view=files) | 仅该 Concept 源码映射 |

只接受规范化正式名称；别名必须通过 U05 搜索选择正式名。直接子项固定名称序；横向关系按 outgoing、incoming、undirected 三组再按规范名称排序；limit/offset/revision 保护跨页。祖先路径超长按预算明确省略中段，不能伪造父。数据变化后下一次查询从新 revision 获取；无存储卡片、无后台缓存或全局展开状态。不接受 tree/depth/traverse 参数。

## 4. 施工步骤

**Step 1**：建立顶层模块与统一单节点读面（复用 U01/U02/U03）。读事务同时获得 revision、节点、归属和各组分页；拒绝别名直接定位，内部键在投影边界移除。先用一个真实的 Module 根和一个 Concept 检验名称与摘要。

**Step 2**：实现默认卡片，分别读取子列表、横向出/入/无向及文件。横向邻居附真实节点摘要（可直接 SQL join 或复用现有读取），不能仅返回名字或在注记中重复摘要。小概念一次返回全部核心信息；大概念按组限制，明确续读方式。不要用统一的全邻居 limit 导致 files 被结构边挤掉。输出预算先保证本节点/summary，再按组截取完整记录并报告 more。任何查询不得读取目标项目源码。

**Step 3**：实现 children、relations、files 的直接列表分页。children 不含根、不枚举孙辈，has_children 通过实际直接子项存在性得到；relations 不追踪第二跳，不展开邻居的子节点或文件，不因依赖环而重复访问；files 仅该概念。复用 U02/U03，避免通用图遍历组件。内部子树枚举仍由 U02/U05/U04 用于范围查询、校验和递归删除。

**Step 4**：加入必要输入组合校验、图修订对照、输出预算。使用大摘要、多子节点、多关系、多个映射 fixture 验证不会返回非法 JSON 或遗漏提示。依赖环只返回真实直接关系；根下子树很大时也不读取所有后代。不得返回合成邻居摘要或泄露内部键。

**Step 5**：用 spec 04 Payment Editor 实际查询，证明一次卡片足以获得两依赖的摘要、数据边界和源码路径；`Working Copy` 的 children 只含其实际直接概念，`Authoring` 的 children 不含孙辈。再按名称打开其中一个子概念或横向邻居。改名/移树后 card 直接变化。按 spec 05 核对示例内容，而非以字段齐全代替语义有用。为 U09/U10 提供稳定投影结构。

## 5. 验收

- Module 与 Concept 默认信息符合职责，不返回无关源码；已知名称直接打开。
- 依赖反向显示 used_by，无向只显示一次；邻居摘要、note 和角色/符号无丢失。不递归展开邻居；依赖环不影响读面。
- 20+ 子项/关系/文件分页可达全部，more 与实际数量一致；没有静默截断和多次重复投影。
- 读图不读磁盘、不写 DB，文件缺失不会破坏卡片；明确 not_checked。
- 过时 revision、仅别名地址、非法 view/offset 及旧 tree/depth 参数失败，不能自动选择。
- 实际 fixture 卡片允许读者判断 Payment Editor 使用哪个数据合同、哪个公共修改入口、哪个运行行为必须区分，以及最先阅读的文件。知识内容不正确时修正节点或映射，而非增加遍历服务。

非目标：DFS 专用工具、多跳图遍历、Evidence 视图、Agent 自动扩图、人工概念组。可选有限邻域深度只在未来实测需要时评估；不在本 Task 注册参数或写预留代码。U06 不接管真实文件读取，不承担自动知识生成；正式建图质量验收归 U11。

## 6. 施工记录

2026-12-01 从 `2e92acf` 开工。`codegraph.inspect` 提供项目根和概念卡片，按各自的直接列表分页。固定样本核对空库与四顶层 Module、Payment Editor 两条依赖和两条源码映射、Working Copy 与 Authoring 的直接层级。通过深链、依赖环、离线文件、变动修订和输出预算用例。统一专项 22 项通过。
