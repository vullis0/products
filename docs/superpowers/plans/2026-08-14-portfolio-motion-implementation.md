# Portfolio Motion System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the portfolio's basic section fade-ins with a 2.8-second opening sequence and a coordinated GSAP + ScrollTrigger motion system.

**Architecture:** A single `usePortfolioMotion` hook owns GSAP registration, opening and scroll timelines, responsive motion values, reduced-motion behavior, and cleanup. Existing React components only expose stable `data-motion-*` markers, while `OpeningOverlay` supplies the opening-stage DOM.

**Tech Stack:** React, Vite, GSAP 3.15, ScrollTrigger, Node test runner, CSS custom properties.

---

### Task 1: Lock The Motion Contracts With Failing Tests

**Files:**
- Modify: `src/data/content.test.js`
- Test: `src/data/content.test.js`

- [ ] **Step 1: Read new motion source files in the test fixture**

Add source readers that intentionally fail until the implementation files exist:

```js
const motionHookSource = readFileSync(new URL('../hooks/usePortfolioMotion.js', import.meta.url), 'utf8')
const openingSource = readFileSync(new URL('../components/OpeningOverlay.jsx', import.meta.url), 'utf8')
const aboutSource = readFileSync(new URL('../components/AboutSection.jsx', import.meta.url), 'utf8')
const workSource = readFileSync(new URL('../components/WorkSection.jsx', import.meta.url), 'utf8')
const capabilitiesSource = readFileSync(new URL('../components/CapabilitiesSection.jsx', import.meta.url), 'utf8')
const contactSource = readFileSync(new URL('../components/ContactSection.jsx', import.meta.url), 'utf8')
const navigationSource = readFileSync(new URL('../components/SiteNavigation.jsx', import.meta.url), 'utf8')
const tokenStyles = readFileSync(new URL('../styles/tokens.css', import.meta.url), 'utf8')
```

- [ ] **Step 2: Add behavior contracts**

```js
test('portfolio motion is orchestrated by GSAP and ScrollTrigger', () => {
  assert.match(motionHookSource, /from ['"]gsap['"]/) 
  assert.match(motionHookSource, /ScrollTrigger/)
  assert.match(motionHookSource, /gsap\.context/)
  assert.match(motionHookSource, /gsap\.matchMedia/)
  assert.match(motionHookSource, /prefers-reduced-motion:\s*reduce/)
})

test('opening animation has a dedicated overlay and a single app-level controller', () => {
  assert.match(openingSource, /opening-overlay__panel/)
  assert.match(openingSource, /opening-overlay__line/)
  assert.match(appSource, /usePortfolioMotion/)
  assert.match(appSource, /<OpeningOverlay\s*\/>/)
  assert.doesNotMatch(appSource, /new IntersectionObserver/)
})

test('page sections expose stable motion markers', () => {
  assert.match(navigationSource, /data-motion-nav/)
  assert.match(heroSource, /data-motion-hero-title/)
  assert.match(aboutSource, /data-motion-section/)
  assert.match(workSource, /data-motion-card/)
  assert.match(capabilitiesSource, /data-motion-card/)
  assert.match(contactSource, /data-motion-contact-wipe/)
})

test('motion styling includes opening, reveal, and reduced-motion contracts', () => {
  assert.match(tokenStyles, /--duration-opening:/)
  assert.match(globalStyles, /\.opening-overlay/)
  assert.match(globalStyles, /\.motion-clip/)
  assert.match(globalStyles, /prefers-reduced-motion:\s*reduce/)
})
```

- [ ] **Step 3: Run the suite and verify RED**

Run: `npm test`

Expected: FAIL because `usePortfolioMotion.js` and `OpeningOverlay.jsx` do not exist.

### Task 2: Add Opening Overlay And Semantic Motion Markers

**Files:**
- Create: `src/components/OpeningOverlay.jsx`
- Modify: `src/App.jsx`
- Modify: `src/components/SiteNavigation.jsx`
- Modify: `src/components/HeroSection.jsx`
- Modify: `src/components/AboutSection.jsx`
- Modify: `src/components/WorkSection.jsx`
- Modify: `src/components/CapabilitiesSection.jsx`
- Modify: `src/components/ContactSection.jsx`
- Test: `src/data/content.test.js`

- [ ] **Step 1: Create the opening-stage component**

```jsx
export function OpeningOverlay() {
  return (
    <div className="opening-overlay" data-motion-opening aria-hidden="true">
      <div className="opening-overlay__panel" data-opening-panel />
      <div className="opening-overlay__identity">
        <span data-opening-label>VULLIS / 01</span>
        <span data-opening-label>AI DESIGNER</span>
      </div>
      <span className="opening-overlay__line" data-opening-line />
      <span className="opening-overlay__sweep" data-opening-sweep />
    </div>
  )
}
```

- [ ] **Step 2: Mount a single motion root**

Replace the IntersectionObserver in `App.jsx` with a root ref and the controller hook:

```jsx
const rootRef = useRef(null)
usePortfolioMotion(rootRef)

return (
  <div ref={rootRef} className="portfolio-root">
    <OpeningOverlay />
    <SiteNavigation />
    <main>
      <HeroSection />
      <AboutSection />
      <WorkSection />
      <CapabilitiesSection />
      <ContactSection />
    </main>
  </div>
)
```

- [ ] **Step 3: Add stable markers without changing content**

Apply these contracts:

```jsx
<header className="topbar" data-motion-nav>
<div className="hero__grainient" data-motion-hero-bg>
<div className="hero__eyebrow" data-motion-hero-meta>
<div data-motion-hero-title className="motion-clip">
  <MaskedHeading reveal="none" ... />
</div>
<p className="hero__description" data-motion-hero-meta>
<div className="hero__footer" data-motion-hero-meta>
```

For each content section:

```jsx
<section data-motion-section ...>
<div className="section-heading-row" data-motion-label>
<h2 className="motion-clip" data-motion-heading>
<p data-motion-copy>
<article data-motion-card>
<figure data-motion-image>
```

Add a real wipe element inside Contact:

```jsx
<span className="contact-section__wipe" data-motion-contact-wipe aria-hidden="true" />
```

- [ ] **Step 4: Run tests**

Run: `npm test`

Expected: marker and overlay contracts pass; controller and CSS contracts remain RED.

### Task 3: Implement The Central GSAP Controller

**Files:**
- Create: `src/hooks/usePortfolioMotion.js`
- Modify: `src/App.jsx`
- Test: `src/data/content.test.js`

- [ ] **Step 1: Register ScrollTrigger and establish cleanup**

```js
import { useLayoutEffect } from 'react'
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'

gsap.registerPlugin(ScrollTrigger)

export function usePortfolioMotion(rootRef) {
  useLayoutEffect(() => {
    const root = rootRef.current
    if (!root) return undefined

    const html = document.documentElement
    const media = gsap.matchMedia()
    html.classList.add('motion-ready')

    const context = gsap.context(() => {
      // Opening and section timelines are added in the next steps.
    }, root)

    return () => {
      context.revert()
      media.revert()
      html.classList.remove('motion-ready', 'opening-complete')
    }
  }, [rootRef])
}
```

- [ ] **Step 2: Build the 2.8-second opening timeline**

Use one timeline with `power4.out`, `expo.out`, and `power3.inOut`. Set the title to `yPercent: 115`, `scaleX: 0.84`, and `scaleY: 1.08`, then restore it before revealing the description. Animate `[data-opening-panel]`, `[data-opening-line]`, and `[data-opening-sweep]`, and finish by adding `opening-complete` to `<html>`.

The timeline must include this completion guard:

```js
const finishOpening = () => {
  html.classList.add('opening-complete')
  gsap.set('[data-motion-opening]', { autoAlpha: 0, pointerEvents: 'none' })
  ScrollTrigger.refresh()
}
```

- [ ] **Step 3: Build section timelines**

For every `[data-motion-section]`, create one `gsap.timeline`:

```js
const timeline = gsap.timeline({
  scrollTrigger: {
    trigger: section,
    start: 'top 78%',
    once: true,
  },
})

timeline
  .from(label, { y: 28, autoAlpha: 0, duration: 0.9, ease: 'power3.out' })
  .from(heading, { y: 110, scaleX: 0.92, scaleY: 0.82, autoAlpha: 0, duration: 1.35, ease: 'power4.out' }, '-=0.55')
  .from(copy, { y: 42, autoAlpha: 0, duration: 1.05, ease: 'power3.out' }, '-=0.75')
  .from(cards, { y: 90, autoAlpha: 0, duration: 1.2, stagger: 0.14, ease: 'power4.out' }, '-=0.65')
```

Filter missing nodes before passing them to GSAP.

- [ ] **Step 4: Add image reveals and parallax**

For each `[data-motion-image]`, animate `clipPath` from `inset(0 0 100% 0)` and its image from `scale: 1.12`. On desktop add scrubbed `yPercent: -4` to `4`; on mobile use `-1.5` to `1.5`.

- [ ] **Step 5: Add reduced-motion and mobile branches**

Use `media.add('(prefers-reduced-motion: reduce)', ...)` to immediately reveal all targets, hide the overlay, and avoid creating ScrollTriggers. Use `(min-width: 901px)` and `(max-width: 900px)` branches for parallax distance and stagger.

- [ ] **Step 6: Run tests and verify GREEN for controller contracts**

Run: `npm test`

Expected: GSAP, ScrollTrigger, cleanup, reduced-motion, opening, and marker contracts pass; CSS contract remains RED.

### Task 4: Add Motion Tokens And Visual States

**Files:**
- Modify: `src/styles/tokens.css`
- Modify: `src/styles/global.css`
- Test: `src/data/content.test.js`

- [ ] **Step 1: Add semantic artistic-motion tokens**

```css
:root {
  --duration-opening: 2.8s;
  --duration-reveal: 1.35s;
  --duration-stagger: 0.14s;
  --ease-expressive: cubic-bezier(0.16, 1, 0.3, 1);
  --z-opening: 1600;
}
```

- [ ] **Step 2: Add opening overlay styling**

The overlay defaults to hidden so a JavaScript failure never blocks content. Only `.motion-ready` reveals it, and `.opening-complete` hides it permanently:

```css
.opening-overlay { position: fixed; inset: 0; z-index: var(--z-opening); visibility: hidden; pointer-events: none; }
.motion-ready .opening-overlay { visibility: visible; pointer-events: auto; }
.opening-complete .opening-overlay { visibility: hidden; pointer-events: none; }
.opening-overlay__panel { position: absolute; inset: 0; background: #030914; }
.opening-overlay__line { transform-origin: left center; }
.opening-overlay__sweep { position: absolute; inset: 0; background: var(--color-accent); transform: scaleY(0); }
```

Use the existing accent token and restrained glass styling; do not add neon glow or rounded cards.

- [ ] **Step 3: Add clipping and image performance rules**

```css
.motion-clip { overflow: hidden; }
[data-motion-image] { overflow: hidden; }
[data-motion-image] img { will-change: transform; }
[data-motion-heading], [data-motion-card] { transform-origin: 50% 100%; }
.contact-section { isolation: isolate; }
.contact-section__wipe { position: absolute; inset: 0; z-index: -1; background: var(--color-accent); transform-origin: left center; }
```

- [ ] **Step 4: Remove obsolete reveal CSS**

Delete `.reveal` and `.reveal.is-visible`. Remove `reveal` class names from the sections so no CSS transition competes with GSAP.

- [ ] **Step 5: Add reduced-motion CSS fallback**

```css
@media (prefers-reduced-motion: reduce) {
  .opening-overlay { display: none !important; }
  [data-motion-section], [data-motion-heading], [data-motion-card], [data-motion-image], [data-motion-hero-title], [data-motion-hero-meta] {
    opacity: 1 !important;
    transform: none !important;
    clip-path: none !important;
  }
}
```

- [ ] **Step 6: Run the full test suite**

Run: `npm test`

Expected: all tests pass with zero failures.

### Task 5: Browser And Build Verification

**Files:**
- Verify: `src/hooks/usePortfolioMotion.js`
- Verify: `src/styles/global.css`
- Verify: `dist/`

- [ ] **Step 1: Run the production build**

Run: `npm run build`

Expected: Vite exits with code 0 and emits `dist/index.html` plus CSS and JavaScript assets.

- [ ] **Step 2: Verify the opening at 1600x900**

Open `http://localhost:5173/`, reload, and confirm:

- Opening overlay is initially visible.
- Hero title starts clipped and compressed, then settles fully.
- Overlay has `visibility: hidden` and `pointer-events: none` after approximately 2.8 seconds.
- No title clipping or horizontal overflow occurs.

- [ ] **Step 3: Verify section timelines**

Scroll to About, Work, Capabilities, and Contact. Confirm headings enter before cards, cards stagger in DOM reading order, images reveal from a clip and exhibit restrained parallax, and Contact completes the page with its wipe and title sequence.

- [ ] **Step 4: Verify responsive layouts**

Check 1900x540, 1600x900, and 390x844. Confirm the short-height Hero remains fully visible, mobile parallax is reduced, text never overlaps, and `document.documentElement.scrollWidth <= document.documentElement.clientWidth`.

- [ ] **Step 5: Verify reduced motion**

Emulate `prefers-reduced-motion: reduce`, reload, and confirm the overlay does not render visibly, all content is immediately readable, and no ScrollTrigger animation hides content.

- [ ] **Step 6: Inspect runtime errors**

Check console logs after opening and after scrolling the full page. Expected: no application errors, GSAP warnings, or duplicate ScrollTrigger registrations.

## Checkpoint Note

`/Users/vullis/myweb` is not a Git worktree, so commit steps cannot be executed. Each completed task must instead be checkpointed by a fresh `npm test` run, and the final state by both `npm test` and `npm run build`.
