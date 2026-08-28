# React Bits Hero Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task with verification checkpoints.

**Goal:** Integrate `MaskedHeading` and `Grainient` into the existing AI designer portfolio Hero while preserving its fixed glass navigation, readable dark palette, and responsive layout.

**Architecture:** `Grainient` owns a self-contained OGL/WebGL canvas background and pauses when hidden or offscreen. `MaskedHeading` owns the SVG text mask, media fill, pointer parallax, and GSAP entrance animation. `HeroSection` composes both layers and keeps the existing video as a low-opacity fallback/texture layer.

**Tech Stack:** React, Vite, OGL, GSAP, CSS, Node test runner.

---

### Task 1: Add dependency and integration contracts

**Files:**
- Modify: `/Users/vullis/myweb/package.json`
- Modify: `/Users/vullis/myweb/src/data/content.test.js`

- [x] Write tests requiring both components, their CSS imports, Hero integration, and dependency declarations.
- [x] Run `npm test` and confirm the new contract test fails before implementation.
- [x] Install `gsap` and `ogl` with npm.

### Task 2: Implement `Grainient`

**Files:**
- Create: `/Users/vullis/myweb/src/components/Grainient.jsx`
- Create: `/Users/vullis/myweb/src/components/Grainient.css`

- [x] Implement a WebGL2 OGL canvas with dark blue/cyan defaults, resize handling, visibility/offscreen pause, and cleanup.
- [x] Keep canvas full-bleed and pointer-events disabled so Hero content remains interactive.
- [x] Run tests and build.

### Task 3: Implement `MaskedHeading`

**Files:**
- Create: `/Users/vullis/myweb/src/components/MaskedHeading.jsx`
- Create: `/Users/vullis/myweb/src/components/MaskedHeading.css`

- [x] Implement responsive word measurement, SVG clip path, image/video fill, pointer parallax, idle drift, reduced-motion handling, and GSAP view reveal.
- [x] Keep semantic heading tag and accessible hidden text fallback.
- [x] Run tests and build.

### Task 4: Compose Hero visuals

**Files:**
- Modify: `/Users/vullis/myweb/src/components/HeroSection.jsx`
- Modify: `/Users/vullis/myweb/src/styles/global.css`

- [x] Render `Grainient` below the existing veil and use `MaskedHeading` for the Hero title.
- [x] Remove video media from the Hero and title mask; keep the MaskedHeading SVG/GSAP behavior with a stable Grainient-style gradient fill.
- [x] Tune the dark cyan palette, heading sizing, and mobile layout for readability.
- [x] Verify desktop/mobile screenshots, WebGL canvas dimensions, title visibility, and fixed navigation while scrolling.

### Task 5: Final verification

- [x] Run `npm test`.
- [x] Run `npm run build`.
- [x] Check the local preview at `http://localhost:5173/` and report any browser limitation explicitly.
