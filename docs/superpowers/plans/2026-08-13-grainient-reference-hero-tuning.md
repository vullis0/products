# Grainient Reference Hero Tuning Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task with verification checkpoints.

**Goal:** Tune the portfolio Hero to match the supplied Grainient reference while preserving the static MaskedHeading effect, fixed glass navigation, and responsive layout.

**Architecture:** Keep Grainient as the only Hero background layer and pass the reference's blue/black palette and motion values through the existing component. Keep MaskedHeading's SVG clip path and GSAP reveal, but style its static fill and Hero layout as a centered, compact, high-contrast display title.

**Tech Stack:** React, Vite, OGL, GSAP, CSS, Node test runner.

---

### Task 1: Lock the reference-style contracts

**Files:**
- Modify: `/Users/vullis/myweb/src/data/content.test.js`

- [x] Add tests requiring reference Grainient colors/parameters and centered Hero heading rules.
- [x] Run `npm test` and confirm the new assertions fail against the current values.

### Task 2: Tune Grainient and MaskedHeading styling

**Files:**
- Modify: `/Users/vullis/myweb/src/components/HeroSection.jsx`
- Modify: `/Users/vullis/myweb/src/components/MaskedHeading.css`
- Modify: `/Users/vullis/myweb/src/styles/global.css`

- [x] Set Grainient to the reference's blue/black palette, medium motion, and soft grain.
- [x] Center the Hero body and heading, tune display size/line-height/letter spacing, and keep the static fill aligned with the same blue palette.
- [x] Keep eyebrow, description, coordinates, footer metadata, and fixed navigation readable over the new composition.
- [x] Add mobile overrides that preserve centered alignment and prevent title overflow.

### Task 3: Verify the complete page

- [x] Run `npm test`.
- [x] Run `npm run build`.
- [x] Check the local preview at `http://localhost:5173/` at desktop and mobile sizes for title visibility, no horizontal overflow, and fixed navigation.
