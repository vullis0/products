# VULLIS Portfolio Motion Design

## Goal

把当前以普通淡入为主的作品集升级为高端设计师与创意机构风格的统一动效系统。动效需要强视觉、慢节奏、无弹跳感，同时保持首屏可读、滚动流畅和移动端稳定。

## Direction

采用集中式 GSAP + ScrollTrigger 编排。组件只声明动效角色，统一控制器负责时间线、触发器、响应式降级和清理，避免每个模块各自定义节奏造成割裂。

现有 Grainient 背景、MaskedHeading 渐变文字、暗色视觉和内容结构保持不变。移除 App 中的 IntersectionObserver 普通淡入逻辑，用完整的 GSAP 时间线替代。

## Motion Language

- 主缓动：`power4.out`、`expo.out`、`power3.inOut`。
- 禁止 `back`、`bounce`、`elastic` 等弹跳缓动。
- Opening 总时长约 2.8 秒，每次刷新播放一次；锚点跳转和返回顶部不重复。
- 模块进入使用 1.1-1.5 秒的慢速位移与遮罩，卡片间 stagger 为 0.10-0.16 秒。
- Hover 继续使用现有快速交互 token，不与 Opening 和滚动时间线混用。

## Architecture

### Motion Controller

新增 `src/hooks/usePortfolioMotion.js`：

- 注册 `ScrollTrigger`。
- 在 `gsap.context()` 中创建 Opening 与分区时间线。
- 使用 `gsap.matchMedia()` 区分桌面、移动端和 reduced-motion。
- 在卸载时执行 context、matchMedia 和 ScrollTrigger 清理。
- 只查询带 `data-motion-*` 标记的节点，不依赖脆弱的 DOM 层级。

### Opening Layer

新增 `src/components/OpeningOverlay.jsx`，提供两层全屏幕布：

- 第一层为深色主幕布，开场时从完整覆盖切换为向上揭开。
- 第二层为蓝色细线或窄色块，在主幕布离场前扫过画面，增强机构感。
- Overlay 完成后设置 `visibility: hidden` 和 `pointer-events: none`，不残留交互阻挡。

### Motion Markup

现有组件增加语义标记：

- `data-motion-nav`：固定导航。
- `data-motion-hero-meta`：Hero 小标签、描述、底部信息。
- `data-motion-hero-title`：首屏 MaskedHeading 容器。
- `data-motion-section`：About、Work、Capabilities、Contact。
- `data-motion-heading`：每个模块的主标题。
- `data-motion-card`：项目卡片、能力卡片、数据项。
- `data-motion-image`：头像与项目图。

## Opening Sequence

1. 页面进入时锁定 Opening overlay 的交互，但不锁定浏览器滚动条宽度。
2. Grainient 背景从 `scale(1.08)` 缓慢归位，形成空间展开感。
3. 导航从上方约 40px 下落并降低模糊度。
4. Hero eyebrow 与 grid label 依次出现。
5. 标题在自身裁切容器内从约 `yPercent: 115` 进入，同时由 `scaleX: 0.84` 和轻微 `scaleY: 1.08` 回到正常比例。
6. 标题稳定后，描述与 Hero footer 以较小位移进入。
7. 幕布向上揭开，蓝色细线扫过并消失；整个流程约 2.8 秒。

MaskedHeading 自带的 mount reveal 改为静态状态，避免与 Opening 时间线重复驱动。

## Scroll Sequences

### Section Headings

- 英文 section label 和分隔线先出现。
- 主标题从 80-120px 下方进入，初始 `scaleY: 0.82`、`scaleX: 0.92`，在遮罩内恢复。
- 说明文字延迟约 0.14 秒进入。
- 每个模块只播放一次，触发点约为 `top 78%`。

### About

- 头像先执行从下向上的 clip reveal。
- 图像从 `scale(1.1)` 缓慢归位。
- 个人介绍、联系方式和数据项依次 stagger 出现。

### Projects

- 项目卡片按视觉阅读顺序 stagger 进入。
- 卡片外层使用位移与透明度；图片遮罩单独揭开，图片从 `scale(1.12)` 归位。
- 桌面端图片使用 ScrollTrigger scrub 产生约 5%-8% 的纵向视差；移动端降低到约 2%-3%。

### Capabilities

- 主标题先进入。
- 四张能力卡从下方约 90px 依次出现，初始不旋转，避免廉价感。
- 卡片内部编号、标题、正文和标签保持整体移动，减少同时动画的图层数量。

### Contact

- 蓝色背景区在进入视口时通过覆盖层横向或纵向铺开。
- 大标题分行从裁切容器中进入。
- 联系信息随后 stagger 出现，footer 最后进入，形成完整收尾。

## Performance And Accessibility

- 优先使用 `transform` 和 `opacity`；`clip-path` 只用于 Opening、标题和图片揭示。
- 视差只操作图片内部层，不改变布局尺寸。
- `will-change` 仅在可动画节点上声明，并限制节点数量。
- Grainient 保持现有 IntersectionObserver 暂停机制。
- `prefers-reduced-motion: reduce` 下跳过 Opening、stagger、scrub 和视差，所有内容立即可见。
- 低于 901px 时缩短位移、减少 stagger；不在移动端运行大幅背景缩放。
- 页面卸载时清理所有时间线与 ScrollTrigger，避免重复挂载和内存泄漏。

## Failure Handling

- JavaScript 未执行或 GSAP 初始化失败时，CSS 默认内容保持可见；只有 `.motion-ready` 存在时才应用动画初始态。
- Opening overlay 由 React 渲染，但默认不阻塞页面；动效控制器启动后才添加活动状态。
- 图片加载失败不影响卡片文字和滚动触发器。

## Testing

- 静态契约测试：确认 GSAP、ScrollTrigger、OpeningOverlay、data-motion 标记和 reduced-motion 分支存在。
- 回归测试：确认旧 IntersectionObserver reveal 逻辑被移除，避免双重动画。
- 浏览器验证：1600x900 桌面、1900x短屏、390x844 移动端。
- 视觉检查：Opening 完成后无覆盖层阻挡；每个模块标题完整显示；卡片 stagger 后布局无偏移；图片视差不产生横向滚动。
- 性能检查：控制台无错误；动画过程中页面尺寸稳定；production build 成功。

## Scope

本次只升级动效与必要的语义标记，不修改文案、色彩体系、模块顺序或内容结构，不引入平滑滚动库和额外动画依赖。
