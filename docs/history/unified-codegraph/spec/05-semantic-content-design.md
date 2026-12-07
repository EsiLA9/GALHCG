# 05 · 工程语义内容设计：Module → Concept → 源码

**性质：建图内容规范、阅读样例与质量验收，不是运行时 API、自动建图算法或新增 Task。** 本文与 spec 01 的两类语义节点、单父归属、横向关系及源码映射共同使用。这里所称 DFS 是展示时先沿一条模块—子模块—概念路径写到底，再返回兄弟分支的顺序，用来观察每一层究竟写什么；它不是 Agent 必须执行的查询步骤，也不要求服务提供 DFS 遍历接口。

## 1. 设计目的：让工程知识能够支撑一次真实施工

面对一项陌生的代码修改，Agent 首先要理解工作范围、数据、已有机制及不能改变的边界，然后才进入源码。图不替代源码、正式机制文档或 Task。本轮不建立任务上下文包、人工概念组、任务流辅助或自动知识生成。

| 读者的实际疑问 | 图应当提供 | 不应由图承担 |
|---|---|---|
| 这个软件由什么组成？ | 顶层 Module 的职责摘要 | 所有源目录或完整项目说明 |
| 这个机制在哪里？ | 唯一正式名称、别名、所属模块、关键关系 | 要求先掌握全部模块 |
| 我在操作什么？ | 关键数据实体、语义、所有权、不变量及合同入口 | 复制完整类型定义 |
| 现有服务能替我做什么？ | 主要输入、产物、变化和边界，真实源码符号 | 伪造 API 或自动选择实现方案 |
| 哪些机制不能随本次修改一起改？ | 横向关联及其原因、作者/运行等职责区别 | 代替 Task 的验收与非目标 |
| 我要读哪份代码？ | 实际相对路径、角色、符号和阅读理由 | 将所有 import 变成边或复制源码 |

一个有价值的概念应当让 Agent 在打开源码之前形成一项可核实的预期。例如「这个入口只修改工作文件，不直接影响正式运行内容」，而不是只知道「它是编辑服务」。判断预期是否成立仍以现行源码和测试为准。

## 2. 层级与内容：每一层回答不同问题

数据库只有 Module / Concept 两种可编辑节点。下面的“一级模块”“子模块”“数据概念”“服务概念”“行为概念”“UI 概念”是写作视角，**不是额外节点类型、标签枚举或必填字段**。深度不固定，不为补齐层级创造空节点。

| 位置或性质 | 最适合写入的内容 | 建议粒度 |
|---|---|---|
| Project（登记实体） | 软件做什么、主要使用场景 | 简明项目简介；由根模块目录补充 |
| 一级 Module | 长期职责、主要能力、拥有/不拥有的对象，外部边界 | 60–150 字为起点 |
| 子 Module | 一组内聚机制，共同管理的对象、生命周期或服务边界 | 40–120 字为起点；不复制父模块 |
| Concept：数据实体 | 数据代表什么、关键组成、所有者、区别于哪些相近数据 | 40–150 字；复杂可更多 |
| Concept：服务/机制 | 何时使用、典型输入、输出或副作用、负责与不负责 | 同上 |
| Concept：业务行为 | 触发条件、主要规则、读写对象、结果与拒绝边界 | 同上 |
| Concept：UI/交互 | 用户能做什么、读取或产生什么、界面与内容所有权区别 | 同上 |
| Concept 的子 Concept | 一个能够独立调查、具有稳定语义的细节 | 有必要才继续深入 |
| SourceLink | path、roles、symbols、note（为什么读） | 每个入口独立、准确 |

字数仅为经验值，已有 summary 上限仍为 500 字符，note 上限仍为 240 字符（spec 01）。不机械填满字数，不强制每个节点交代全部维度；选对该节点有意义的内容。短而准确的摘要胜过重复的长模板。模块名应长期稳定，概念名尽量直接关联工程语言。内部名称约束见 spec 01，不另建本体规则。

### 2.1 何时创建子模块？

一个 Module 是稳定的职责集合，而不是一个目录、一项 Task 或一个类。只有当多个真实概念拥有共同的数据、用途、调用边界或生命周期，并且单独组织可以显著改善导航，才建子模块。可先将重要概念直接挂在 Module 下；后续实际扩展时再整理归属。

例如 `Authoring → Working Copy → PackWorkingCopy / Definition Editing` 的组织具有意义，因为两者共同围绕工作内容的文件修改。但不需要为了所有编辑器的目录结构相同而建立空的 `Infrastructure / Core / Common / Service` 层。

### 2.2 何时创建子概念？

- 有自己的稳定数据语义、不变量、操作规则或重要行为边界。
- 有独立调查需求，例如非法中间输入如何保留、修订冲突如何拒绝、事务怎样共同提交。
- 读者会单独搜索它，或者它有明显不同的源码入口和依赖。

如果父节点一句话足以说清，或者对象只是内部实现细节、普通字段、单个按钮、一次临时调用，就停止拆分。把具体符号放进 SourceLink；不要把每个字段、函数、样式类、文件或 Task 变成节点。单个符号只有本身就是稳定工程概念时才独立建图。

## 3. 写作方法：从实际对象出发，不从抽象架构词出发

建议维护者先选择一个真实工程问题，再读取实际数据结构、实现及直接消费者，确定概念边界。可使用如下思考顺序，而非机械的节点模板：

1. 用正式名称说明对象，例如 `PaymentOptionDef`、`Spot Purchase`、`Payment Editor`。寻找实际使用的术语，不造新名词替代项目已有名称。
2. 首句给对象定义，说明它在工程中的用途；对于服务和行为，尽可能写出从什么到什么。
3. 只补充最重要的语义限制：它是否拥有数据？是否写文件？是否改变玩家状态？是否真的执行某项操作？失败/限制是否决定消费者如何使用？
4. 将具体源码放入映射，至少能找到合同或实现入口；在真实源码出现的稳定符号写进 symbols，别把行号作为持久身份。
5. 用短 note 解释直接依赖或相关关系为何存在，避免把邻居摘要再抄一遍。
6. 检查父子是否互补、是否重复创建同一机制；必要时调整单父归属，保留跨域关联。

### 3.1 同一主题，多个职责，不是重复知识

| 名称 | 所属 | 独立问题 |
|---|---|---|
| PaymentOptionDef | Content | 支付数据是什么结构与语义？ |
| Spot Purchase | Game Runtime | 根据方案如何判断或执行购买？（以实际实现为准） |
| Payment Editor | Authoring UI | 作者如何改变支付定义？ |
| Purchase Presentation | Game UI | 玩家如何看到费用、提交购买？ |

不把以上对象全部叫“支付”。正式名称必须在项目中唯一，别名「支付」可让这些对象一起被找到。概念共享同一合同，不等于它们必须合并或复制到多个父节点。合同一般拥有 `contract` 映射；服务/行为有 `implementation`，必要时附合同与实际消费者；UI 概念应能从 `consumer` 或 `implementation` 直达交互入口。只对核实存在的机制写图。

### 3.2 关系与源码映射应当说什么

- `depends_on` 指明 A 真实消费 B 的能力或数据语义；note 说明为什么，例如「按支付数据合同序列化费用方案」。如果仅知道两个对象有关，使用 `related_to`，不要编造依赖方向。父子表达职责组织，不代表 import 或调用。
- `related_to` 说明有意义的联系，例如「共用支付合同；作者改定义，运行判断玩家资格」。它不是“都在一个模块”或“在同一文件”的默认边。
- `sources.roles` 表明从文件取得什么事实，`symbols` 提供稳定定位线索，`note` 说明具体阅读目的。一个文件可以对应多个节点，每个节点的阅读理由不同。
- 一个没有实际文件入口的叶 Concept 是待改善的导航，不代表必须机械地添加路径。抽象父 Concept 可以依靠子概念提供入口；不要为满足覆盖率伪造映射。

例：`src/ui/payment.ts` 对 Payment Editor 的 note 应为「读取 editPayment 的输入及向 changeDefinition 的委派」，不是「支付有关文件」。`src/contracts/world.ts` 对 Spot Purchase 的 note 应为「确认 costs 与 purchaseOptions 的结构」；不要求把该文件所有类型抄进节点。

## 4. 可直接核对的完整 DFS 内容样例：DemoGame

以下名称、结构和关系对应 [04-fixture-and-acceptance.md](04-fixture-and-acceptance.md) 的固定代码样本。**这是一张以 fixture 为依据的书写样例，不是 AronaClicker 实际源码，也不是额外需要导入的另一份图。** 特别注意，该 fixture 的 `commitCopy` 只返回新对象，`canPurchase` 只判断资格，尚没有持久化、真正的资源扣除或游戏重建。摘要不得把完整产品设想当作现行事实。

### 4.1 Content [Module]

提供支付相关的声明合同及数据含义；描述支付需要的资源、数量和方案，不持有实际玩家资源，也不负责作者修改或运行判断。

#### PaymentOptionDef [Concept · 数据合同]

描述一种支付方式，其中 `costs` 是 `ResourceAmount[]`。`SpotDef.purchaseOptions` 提供多个备选方案；运行判断使用方案之间 OR、方案内费用项 AND。定义本身不代表已扣除的玩家资源。

- aliases：支付方案、支付。
- source：`src/contracts/world.ts`，contract，`PaymentOptionDef`，查费用字段及所属结构；`docs/payment.md`，documentation，查支付逻辑说明。
- 邻居：Payment Editor、Spot Purchase 使用此数据合同（反向 used_by）。

为什么停止：`costs` 只是此样本数据字段，具体 `ResourceAmount` 可直接从合同读到；目前没有独立资源数据处理服务需要调查。不强制新建 `Costs`、`resource`、`amount` 节点。真实工程规模扩大后再判断 ResourceAmount 是否应独立建图。

### 4.2 Authoring [Module]

组织作者侧的工作副本数据及文件文本修改入口。作者修改在副本值中表示，不负责游戏执行或持久化。

#### Working Copy [Module]

围绕当前文件文本差量及修订组织作者修改。提交函数返回新的工作副本值，领域入口不独立维护另一份文件差量。

##### PackWorkingCopy [Concept · 数据实体]

持有 `recordId`、`revision`、`changes`：包记录、工作修订、按路径保存的文本差量。`commitCopy` 返回包含新差量和递增修订的副本值，不直接写磁盘。

- aliases：工作副本。
- source：`src/authoring/working-copy.ts`，contract + implementation，`PackWorkingCopy`、`commitCopy`，确认数据形状和实际返回值。
- 反向 used_by：Definition Editing — 委派提交函数处理差量与修订。

##### Definition Editing [Concept · 服务]

`changeDefinition` 接收副本、目标路径和文本，委派 `commitCopy` 得到新副本值。不自行解析定义、不执行游戏状态修改，也不负责磁盘持久化。

- aliases：定义修改、文件修改。
- source：`src/authoring/edit.ts`，implementation，`changeDefinition`，查看真实委派关系；`src/authoring/working-copy.ts`，implementation，`commitCopy`，理解提交对副本值的影响。
- depends_on：PackWorkingCopy — 差量与修订的统一处理入口。
- 反向 used_by：Payment Editor — 将序列化后的支付文本传给作者修改。

这里两个 Concept 是兄弟，而非父子：一个解释数据与提交机制，另一个解释定义编辑入口，两者有消费关系。无需额外建立 `Revision Increment` 概念，除非修订以后具有独立的并发或一致性规则。

### 4.3 Authoring UI [Module]

将作者侧的支付配置转换为文件变更请求；通过作者修改入口操作内容，不执行玩家购买。

#### Payment Editor [Concept · UI/领域操作]

`editPayment` 接收 `PaymentOptionDef[]` 和工作副本，将方案序列化为文本后委派 `changeDefinition`，目标为 `world/spots.json`。它不扣除资源，不调用运行购买判断。该 fixture 不包含真实表单 DOM，因此不能声称已提供拖拽、增删按钮或输入校验。

- aliases：支付编辑器、支付。
- source：`src/ui/payment.ts`，implementation，`editPayment`，查序列化、目标路径与提交；`src/ui/large-controller.ts`，consumer，`openPaymentEditor`，定位实际调用 editPayment 的打开入口（spec 04 明确给出该消费代码；占位文本不算调用证据）。
- depends_on：PaymentOptionDef — 输入数据结构与支付语义；Definition Editing — 统一文件变更入口。
- related_to：Spot Purchase — 共同使用支付合同，作者修改与运行判断分离。

### 4.4 Game Runtime [Module]

消费支付定义及外部资源查询，判断玩家操作资格。此样本不拥有资源扣除服务；额外 Game Save fixture 仅序列化玩家进度，不写磁盘。

#### Spot Purchase [Concept · 运行判断]

`canPurchase` 接受支付方案和 `has(resource, amount)` 回调，只要任一方案的全部费用均满足即返回 true。它不扣费、不改状态，因此只负责购买资格判断。

- aliases：设施购买、支付。
- source：`src/runtime/purchase.ts`，implementation，`canPurchase`，查 some/every 判断规则；`tests/payment.test.ts`，test，`canPurchase`，核对 OR/AND 验证；`src/contracts/world.ts`，contract，`PaymentOptionDef`，确认输入合同。
- depends_on：PaymentOptionDef — 运行判断消费支付方案。
- related_to：Payment Editor — 共用合同，不等于直接调用。

#### Game Save [Concept · 运行数据输出]

`serializeGameSave` 接收包含 gold 和 spotIds 的 PlayerState，生成 JSON 文本。不修改作者定义或玩家输入对象，也不直接持久化文件。

- aliases：存档；保存（玩家语境：游戏进度序列化）。
- source：`src/runtime/save.ts`，contract + implementation，`PlayerState`、`serializeGameSave`，查数据形状与输出。
- 与 Definition Editing 共享口语「保存」，但不因此添加依赖。后者 aliases 的「保存」note 说明作者提交工作副本，不是磁盘持久化。统一搜索能够区分两者（见 spec06）。

### 4.5 读到哪个层级就足够？

- 从 Project 的根模块摘要，可以看出作者修改与运行判断是不同职责。
- 从 Payment Editor 的卡片及邻居摘要，可以确定本次调整应去数据合同和编辑入口，而非先改运行购买算法。
- 如果要修改费用结构，按名称继续检查 PaymentOptionDef；如果要修改提交方式，检查 Definition Editing；然后直接读取实际文件和符号。
- 不需要展开 Game Runtime 全部节点，也不需要把 Content 全部后代作为上下文。没有 DFS 运行接口同样能完成此次调查。

## 5. 进一步的节点内容 Demo：AronaClicker 八类职责

下面用于说明不同软件职责的摘要写法与合适粒度。名称和结构参考此前 AronaClicker 职责讨论；**这些是拟议内容样例，并非本包对当前 AronaClicker 全仓源码的核实结果，不能直接批量写进现行图。** 若用于实际建图，必须读取本地真实数据、实现及消费者，并按真实能力调整描述，尤其不可将 0457–0482 的目标行为当成已实现。

### 5.1 Application → Runtime Lifecycle → Runtime Reconstruction

**Application（Module）**：组织宿主、应用启动与运行实例生命周期，将数据包、引擎、领域服务和界面接入同一个运行环境。不实现具体的支付、剧情或编辑字段规则。

- **Runtime Lifecycle（Module）**：管理运行实例的创建、暂停、恢复、重建及回收。长期应用状态与一次游戏运行中的领域状态具有不同生命周期。
  - **Runtime Reconstruction（Concept）**：从确定的内容组合构建运行候选，处理游戏检查点及应用成功/失败的切换。只应在有真实全量重建入口时登记；是否复用旧实例以源码为准。典型入口候选 `runtime.ts` 的应用与恢复函数；横向关联固定候选、Registry 和游戏存档。

停止：不把每个 try/catch、初始化函数或清理步骤拆为概念。如果「恢复检查点」本身有独立协议和常见施工需求，则可以进一步拆为独立概念。

### 5.2 Engine → Conditions → ConditionGroup → Condition Evaluation

**Engine（Module）**：提供与具体业务相对独立的条件、效果、事件、数值和时间执行机制，领域通过实际合同提供所需数据与行为。

- **Conditions（Module）**：组织条件数据、求值与相关依赖机制，为可见性、触发及行动资格提供判断入口。
  - **ConditionGroup（Concept）**：表示可组合的条件描述，供领域提供条件及上下文；需从当前实际类型确定允许的逻辑变体。
    - **Condition Evaluation（Concept）**：消费条件描述和执行上下文，输出条件判断结果。应核对它是否纯读、依赖哪些状态及真实错误语义；这些行为而非全部条件枚举值得写入摘要。

映射：从实际数据合同定位 ConditionGroup，从求值实现和测试定位计算边界；关系 note 指明可见性或剧情触发为何消费条件系统。停止于普通条件分支及实现辅助函数。

### 5.3 Content → World Definitions → SpotDef → PaymentOptionDef

**Content（Module）**：提供数据包来源、定义合同、组合与有效定义、校验及资源入口；内容定义与玩家状态分开。

- **World Definitions（Module）**：组织 Init、Area、Spot 等世界内容定义，说明它们的归属与引用而非玩家当前状态。
  - **SpotDef（Concept）**：描述设施的静态内容、所属、支付和功能配置等。运行拥有状态、当前等级等由实际运行领域负责；字段列表以当前合同为准。
    - **PaymentOptionDef（Concept）**：描述一个支付方案及其费用结构；如果实际运行规则确认多个方案 OR、单方案费用 AND，就记录该规则，并连接实际购买与费用编辑消费者。

此处可以进一步细化具有独立语义的 LevelUpgradeDef、SpotFunctionalityDef，而不为 name、description 等普通字段建图。真实 SourceLink 指向合同符号，不将整个 world.ts 当成一个概念。

### 5.4 Authoring → Working Copy → PackWorkingCopy → WorkingFieldInput

**Authoring（Module）**：提供作者内容读取、定位、修改、持久化和构建输入。作者内容与正式运行内容的边界应明确。

- **Working Copy（Module）**：组织工作文件、修订、待修正输入及持久化。目标为每个接管包唯一可写内容；实际接管范围需要核实。
  - **PackWorkingCopy（Concept）**：以包记录为单位维护基线、差量和工作修订；作者文件与已经应用的游戏定义不是同一数据。`working-copy.ts` 中真实类型及读写入口是主要候选映射。
    - **WorkingFieldInput（Concept）**：保留暂不能转成合法字段值的原始输入（例如数字框中的 `-`）。原合法文件值与待修正输入具有不同用途；需要核实其何时产生修订、何时清除及是否阻止构建。
  - **Working Copy Persistence（Concept）**：持久化特定工作修订；保存成功与运行采用成功是不同事件。真实 `flush` 调用方及失败处理应在代码中定位，不能仅根据存在的方法推断所有编辑均已自动保存。

停止于普通字段；保留具有特殊生命周期或跨编辑器约束的子概念。关系可连接固定候选、作者读取与公共定义修改，说明共享能力，不复制其摘要。

### 5.5 Game Runtime → World → Spot Purchase

**Game Runtime（Module）**：使用有效定义处理实际玩家操作与游戏状态变化。世界、剧情、经济、地图和作战分别拥有真实领域行为。

- **World（Module）**：组织世界线、区域与设施的发现、进入、购买、使用等实际机制。
  - **Spot Purchase（Concept）**：根据设施定义与玩家资源判断购买资格，随后按实际领域命令处理费用和状态变化。必须确认资格查询与真实提交是否分离、失败是否产生副作用；仅有资格检查则不能声称已执行完整购买。

关系说明合同 `PaymentOptionDef`、资源查询与状态提交分别提供什么。源码映射指向实际购买入口和测试，而非整个经济目录。

### 5.6 UI Infrastructure → Workspace Layout → Expected & Actual Width

**UI Infrastructure（Module）**：提供公共工作区、布局、导航、刷新及交互机制，不保存领域内容。

- **Workspace Layout（Module）**：组织栏位、布局模式、宽度及恢复策略，提供玩家或作者工作区的公共布局能力。
  - **Expected & Actual Width（Concept）**：期望栏宽表达用户选择，实际栏宽受可用空间限制；窗口缩小不应把临时实际值覆盖为长期期望值。只有真实行为核实后才写为现行规则。映射应定位实际布局服务、约束计算与拖拽消费者。

此概念虽然只涉及少数状态值，却对应重要交互合同，值得独立登记。默认像素、CSS 颜色及每个拖动事件不独立建图。

### 5.7 Game UI → World UI → Purchase Presentation

**Game UI（Module）**：将游戏定义与玩家事实呈现为可操作界面，通过领域命令处理玩家输入，不自行维护资源和运行事实。

- **World UI（Module）**：提供世界导航、区域与设施使用等玩家入口。
  - **Purchase Presentation（Concept）**：展示支付方案、当前资格和反馈，将玩家选择交给实际购买命令。数据落点是领域状态服务而非 DOM。关系关联 Spot Purchase 与 PaymentOptionDef；若现行界面只有简单费用展示，不写未实现的方案选择或拒绝提示。

停止：同一购买呈现中的普通标签、价格文本和按钮不分别建图。若某种交互涉及独立规则（例如多个方案的选择确认），再细分。

### 5.8 Authoring UI → Story Editor → Canvas → Node Insertion

**Authoring UI（Module）**：通过工作台组织内容浏览、编辑、诊断及试播界面。界面实例不拥有独立的正式文件内容。

- **Story Editor（Module）**：组织 Story 定义的结构化浏览、编辑及预览。
  - **Canvas（Concept）**：呈现节点和 Stage 的关系，支持实际实现的选择、插入、排序等操作；界面选择与业务内容分离。
    - **Node Insertion（Concept）**：按选定节点类型与插入位置形成领域修改；如果该节点需要配套 Stage，则按真实规则联合处理。只记录已经实现的操作及其边界；尚未迁移的写入口不能说成已走公共提交。映射候选为实际 `story-editor/controller.ts` 内节点创建与提交入口，符号名需当场核实；横向依赖 Story 数据合同和实际定义修改能力。

这一分支可以较深，因为节点插入是一项独立施工场景，具有实际数据结构及变更规则。单个“+”按钮没有独立语义，无需建图。

## 5.9 语言信息如何写入节点（不是另一个词典）

上面样例中的 aliases 简写为文字列表，只为便于阅读；真实协议为对象数组 `{text,note?}`。例如 PaymentOptionDef 的 `支付` note 是「谈 JSON 数据结构时的支付」；Payment Editor 的 `支付` note 是「作者编辑费用配置时」，Spot Purchase 的 `支付` note 是「玩家购买资格判断时」。这三处共享词汇、不是同一个概念。直接搜索 `支付` 即同时取得三个对象的摘要、正式名称和语境。普通 `支付方案` 不必写 note。文档型团队约定可以成为正常 Concept，若没有独立知识则不建节点。具体消歧、命名和维护样例见 [06-language-and-concepts](06-language-and-concepts.md)。

## 6. 粒度对照：避免过简，也避免源码复述

以“工作副本保存”为例（写作示意，真实机制必须核对）：

| 程度 | 示例 | 判断 |
|---|---|---|
| 过少 | 负责保存工作副本。 | 标题复述，无法形成工程预期 |
| 一般 | 将作者修改保存至存储。 | 可初步理解，但遗漏版本与运行边界 |
| 合适 | 按包持久化指定工作修订。保存成功不代表游戏采用新内容；失败保留当前内存编辑内容，允许后续重试。 | 明确输入、结果和重要边界；映射到真实保存函数与测试 |
| 过多 | 逐行叙述 Promise 队列、局部变量、异常分支、Map 取键顺序及所有内部函数。 | 容易随重构失效，应留给源码或机制文档 |

另一个数据型例子：「PaymentOptionDef 是支付方案类型」不够；「表达一种支付方式，其 costs 是资源费用集合，方案间 OR、项内 AND；它不是玩家余额」即拥有可用于施工的语义。完整类型、每个字段的可选性及联合类型仍读取源码。

一个节点若必须塞入大量无关的机制，可能需要拆分；若节点内容只是父节点的同义改写，合并或删除。不要强制规定每个分支 3 层、每个 Module 8 个子项、每个概念固定字数或图必须达到某个节点数量。实际工程热点可能较深，稳定简单模块直接映射叶概念即可。

## 7. 这份规范如何落实到现有四类实体与操作

### 7.1 不增加持久化信息

- Module/Concept 的说明进入 `nodes.summary`，正式名称和主要归属进入 `nodes.name`、`parent_id`。
- 术语进入 `nodes.aliases_json` 的 `{text,note?}` 数组，语义关系和原因进入 `relations`，实际文件/符号/阅读理由进入 `sources`。
- 数据内容样例、长篇机制说明和验收问题放在本 spec、真实 Wiki 或测试材料；不为它们创建运行时字段。
- 不增加概念类别、摘要模板 ID、任务标签、排序权重、深度字段、概念组、独立知识图或自动内容评分。

### 7.2 建图与维护的实际操作

维护者用已有 `graph_edit` create/update/rename/move/link/map/unmap 等操作表达内容变更（精确操作字段以 spec 03 为准）。创建一个概念可同时增加它的别名、来源与有依据的直接关系；普通编辑直接带当前 revision 原子提交，可选预览。普通读图不会补写知识。源码变化也不会自动改图或证明摘要错误。

当源文件移动，优先保留概念语义、改映射；真实职责迁移才改主要归属及关系；语义本身消失才考虑删除节点。更新摘要、关系、映射等导致复核失效的规则以 spec 02 为准。复核前查看真实源码和直接消费者，复核标记只能说明当次进行了核对，不能宣称所有实现已经测试通过。模块摘要的人工维护同样只通过正常图编辑，不另建复核实体或后台任务。

### 7.3 用怎样的查询阅读这些知识

`graph_project` 提供项目根与模块摘要；`graph_search` 按名称、别名、符号及摘要定位；`graph_inspect` 返回目标卡片、直接孩子和横向邻居摘要及注记；`graph_read` 读取当前磁盘源码。用户或 Agent 已知名称时可以跳过搜索。根目录、浅层图及核心邻域足以作为多数日常调查入口。

DFS 内容示例可帮助人类从上往下讨论节点写法，但并不意味着工具需要递归返回全部后代。普通查询不应自动读取邻居文件或扩大到多跳。仅在以后有实测的调查需求时考虑对现有邻域查询增加有限深度参数；算法选择不形成独立产品能力。本包没有该施工项。

## 8. 质量验收：用工程问题检查图，而不是只检查结构

U11 必须建立真实内容样本并进行核验。spec 04 的 DemoGame 是固定回归样本；同时以 GALHCG 自身当前已实现代码选择至少三个概念，来自不同类型（数据实体、服务、实际消费者/行为），能够形成一条跨职责的调查链。下面的问题是内容验收方法，不要求开发自动评分器或调用外部模型。

### 8.1 DemoGame 盲读探针

先隐藏源码，只阅读项目根和目标卡片，必要时查看少量直接邻居卡片；记录对以下问题的回答与准备阅读的文件、符号。然后打开真实代码验证这些预期，区分图上说明与源码事实。

| 工程问题 | 图内容应支持的判断 | 源码核实入口 |
|---|---|---|
| 想调整支付配置，首先应读哪里？ | Payment Editor 与 PaymentOptionDef、Definition Editing 的分工 | payment.ts / editPayment；world.ts / PaymentOptionDef；edit.ts / changeDefinition |
| 增加费用项会不会实际扣费？ | 编辑入口不调用运行购买；Spot Purchase 当前也只判断资格 | payment.ts / editPayment；purchase.ts / canPurchase |
| 修改文本如何影响工作副本？ | commitCopy 返回新的 revision/changes；不能声称已持久化 | working-copy.ts / commitCopy |
| 支付方案之间与费用项之间如何组合？ | OR 与 AND，合同定义和运行规则是两层知识 | world.ts / PaymentOptionDef；purchase.ts / canPurchase；对应测试 |
| 想理解真实委派时需要读哪些文件？ | 从关系注记得知消费者与公共入口，不全文扫无关模块 | payment.ts、edit.ts、working-copy.ts 的相应符号 |

### 8.2 GALHCG 自身的真实探针（按最终实现名称核对）

可围绕实际实现选择问题，例如：改正式名称是否会丢失关系？文件映射的路径是否需要预先登记 File 节点？读取普通卡片会不会检查磁盘或更新复核状态？这些问题应能找到实体、直接服务、真实实现和相关测试。不要为了本规范固定虚构函数名或规定一定要以某个文件作为入口。

验收时按当前源码记录：

```text
问题：
起始节点及根模块信息：
查看的直接邻居与理由：
据图得到的预期（数据、操作、边界）：
准备阅读的路径 / 符号：
实际源码与测试支持/否定了什么：
知识缺口、错误或无关信息：
本次改图内容（如需要）及重新查询结果：
```

### 8.3 可接受与不可接受的结果

| 检查方面 | 通过示例 | 不通过示例 |
|---|---|---|
| 职责 | 父子摘要补充不同层次的知识 | 全树都写“负责管理和处理” |
| 数据 | 能区分定义、副本、运行事实 | 把游戏 Registry 当作者文件权威 |
| 行为 | 有输入、产物、副作用或关键规则 | 声称只凭名称可判定行为正确 |
| 依赖 | 有真实消费和短原因 | 以同文件、名称相似就建依赖 |
| 导航 | 从源路径、符号、note 直达关键实现 | 映射整个目录或所有 import |
| 真实性 | 区分实际已实现与设想；来源可核实 | 将目标架构或 Task 说明写成现行事实 |
| 粒度 | 在独立调查问题处停止拆分 | 字段、按钮和文件全部变成节点 |

发现问题先修改知识本身，使用正常图编辑操作，再复读确认。不能以增加 DFS、多跳深度、更多节点或扩长摘要来掩盖错误的职责划分。结构测试和 MCP 测试只能证明信息可读写，不能证明知识有用；语义验收也不等于软件代码通过测试。记录真实路径、实际调用和必要的核实结果即可，不虚构 Agent 成功率或节省 token。
