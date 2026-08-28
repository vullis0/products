import test from 'node:test'
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { portfolioContent } from './content.js'

const globalStyles = readFileSync(new URL('../styles/global.css', import.meta.url), 'utf8')
const indexSource = readFileSync(new URL('../../index.html', import.meta.url), 'utf8')
const appSource = readFileSync(new URL('../App.jsx', import.meta.url), 'utf8')
const heroSource = readFileSync(new URL('../components/HeroSection.jsx', import.meta.url), 'utf8')
const grainientSource = readFileSync(new URL('../components/Grainient.jsx', import.meta.url), 'utf8')
const maskedHeadingSource = readFileSync(new URL('../components/MaskedHeading.jsx', import.meta.url), 'utf8')
const maskedHeadingStyles = readFileSync(new URL('../components/MaskedHeading.css', import.meta.url), 'utf8')
const motionHookUrl = new URL('../hooks/usePortfolioMotion.js', import.meta.url)
const openingUrl = new URL('../components/OpeningOverlay.jsx', import.meta.url)
const motionHookSource = existsSync(motionHookUrl) ? readFileSync(motionHookUrl, 'utf8') : ''
const openingSource = existsSync(openingUrl) ? readFileSync(openingUrl, 'utf8') : ''
const aboutSource = readFileSync(new URL('../components/AboutSection.jsx', import.meta.url), 'utf8')
const workSource = readFileSync(new URL('../components/WorkSection.jsx', import.meta.url), 'utf8')
const capabilitiesSource = readFileSync(new URL('../components/CapabilitiesSection.jsx', import.meta.url), 'utf8')
const contactSource = readFileSync(new URL('../components/ContactSection.jsx', import.meta.url), 'utf8')
const navigationSource = readFileSync(new URL('../components/SiteNavigation.jsx', import.meta.url), 'utf8')
const tokenStyles = readFileSync(new URL('../styles/tokens.css', import.meta.url), 'utf8')

test('portfolio content exposes the sections required by the page', () => {
  assert.equal(typeof portfolioContent.brand.name, 'string')
  assert.equal('video' in portfolioContent.hero, false)
  assert.equal('videoSource' in portfolioContent.hero, false)
  assert.equal(typeof portfolioContent.hero.directionHint, 'string')
  assert.equal(typeof portfolioContent.hero.gridLabel, 'string')
  assert.ok(portfolioContent.projects.length >= 2)
  assert.equal(portfolioContent.capabilities.length, 4)
  assert.equal(typeof portfolioContent.contact.email, 'string')
})

test('portfolio identity and resume content use the VULLIS profile', () => {
  assert.equal(portfolioContent.brand.name, 'VULLIS')
  assert.equal(portfolioContent.brand.role, 'AI DESIGNER')
  assert.equal(portfolioContent.brand.mark, 'VULLIS / 01')
  assert.match(portfolioContent.about.intro, /vullis/i)
  assert.equal(portfolioContent.about.email, '1215687515@qq.com')
  assert.equal(portfolioContent.about.phone, '19818261839')
  assert.equal(portfolioContent.projects.length, 2)
  assert.match(portfolioContent.projects[0].title, /Privacy Compliance/i)
  assert.match(portfolioContent.projects[1].title, /Agent Harness/i)
  assert.equal(portfolioContent.stats[0].value, '95%')
  assert.equal(portfolioContent.stats[1].value, '60→0')
  assert.match(portfolioContent.capabilities[0].title, /Agent Architecture/i)
})

test('document metadata uses the VULLIS website identity', () => {
  assert.match(indexSource, /<title>VULLIS\/AI DESIGNER<\/title>/)
  assert.match(indexSource, /VULLIS 的 AI 应用开发个人作品集/)
})

test('interactive links expose a visible hover color contract', () => {
  const accentSelectors = ['scroll-cue', 'text-link', 'social-list a']
  accentSelectors.forEach((selector) => {
    const escapedSelector = selector.replace(' ', '\\s+')
    const hoverRule = new RegExp(`\\.${escapedSelector}:hover\\s*\\{[^}]*color:\\s*var\\(--color-accent\\)`)
    assert.match(globalStyles, hoverRule, `${selector} should switch to the accent color on hover`)
  })
  assert.match(globalStyles, /\.contact-links a:hover\s*\{[^}]*color:\s*var\(--color-text\)/, 'contact links should switch to a light color on the accent background')
  assert.match(globalStyles, /\.contact-footer a:hover\s*\{[^}]*color:\s*var\(--color-text\)/, 'footer action should switch to a light color on hover')
})

test('top navigation exposes a fixed glass surface contract', () => {
  assert.match(globalStyles, /\.topbar\s*\{[^}]*position:\s*fixed/, 'topbar should stay fixed at the viewport top')
  assert.match(globalStyles, /\.topbar\s*\{[^}]*backdrop-filter:\s*blur\(/, 'topbar should use a frosted glass blur')
  assert.match(globalStyles, /\.topbar\s*\{[^}]*z-index:\s*\d+/, 'topbar should sit above hero media')
})

test('top navigation is mounted outside the hero stacking context', () => {
  assert.match(appSource, /<SiteNavigation\s*\/>\s*<HeroSection\s*\/>/, 'navigation should be rendered at the app level before Hero')
})

test('React Bits hero effects are integrated with local component contracts', () => {
  assert.match(heroSource, /lazy\(\(\) => import\(['"]\.\/Grainient\.jsx['"]\)\)/, 'Hero should split Grainient into an async chunk')
  assert.match(heroSource, /import MaskedHeading from ['"]\.\/MaskedHeading\.jsx['"]/, 'Hero should import MaskedHeading')
  assert.match(heroSource, /<Grainient\b/, 'Hero should render Grainient')
  assert.match(heroSource, /<MaskedHeading\b/, 'Hero should render MaskedHeading')
  assert.match(grainientSource, /from ['"]ogl['"]/, 'Grainient should use OGL')
  assert.match(maskedHeadingSource, /from ['"]gsap['"]/, 'MaskedHeading should use GSAP')
})

test('masked heading keeps a stable gradient fill layer', () => {
  assert.match(maskedHeadingStyles, /\.masked-heading__fill[^}]*background:/, 'masked title should use a stable gradient fill')
})

test('hero title keeps the MaskedHeading effect without rendering video media', () => {
  assert.doesNotMatch(heroSource, /<video\s+className="hero__video"/, 'Hero should no longer render a background video')
  assert.doesNotMatch(heroSource, /mediaType="video"/, 'MaskedHeading should no longer use video media')
  assert.doesNotMatch(heroSource, /\bmediaType=/, 'Hero should not leak an unsupported mediaType prop to the heading DOM')
  assert.doesNotMatch(heroSource, /src=\{hero\.video\}/, 'Hero should not pass the video asset into the title mask')
  assert.match(maskedHeadingSource, /className="masked-heading__fill"/, 'MaskedHeading should expose a static fill layer')
  assert.match(maskedHeadingStyles, /\.masked-heading__fill[^}]*background:/, 'MaskedHeading fill should use a stable gradient')
})

test('hero removes the side arrow and coordinate annotation from the title area', () => {
  assert.doesNotMatch(heroSource, /hero__direction/, 'Hero should not render the side arrow control')
  assert.doesNotMatch(heroSource, /hero__coordinates/, 'Hero should not render the vertical coordinate annotation')
})

test('hero matches the supplied Grainient reference palette and motion', () => {
  assert.match(heroSource, /color1="#64aeff"/, 'Hero should use the reference primary blue')
  assert.match(heroSource, /color2="#000000"/, 'Hero should use the reference black secondary color')
  assert.match(heroSource, /color3="#4a6fa0"/, 'Hero should use the reference muted blue base')
  assert.match(heroSource, /timeSpeed=\{2\.95\}/, 'Hero should use the reference motion speed')
  assert.match(heroSource, /grainAnimated=\{false\}/, 'Hero grain should remain stable like the reference')
})

test('hero title uses centered reference-style display typography', () => {
  assert.match(globalStyles, /\.hero__body\s*\{[^}]*text-align:\s*center/, 'Hero content should be centered')
  assert.match(globalStyles, /\.hero__masked-heading\s*\{[^}]*font-size:\s*clamp\(/, 'Hero title should define a display size range')
  assert.match(globalStyles, /\.hero__masked-heading\s*\{[^}]*line-height:\s*1\.06/, 'Hero title should reserve the full glyph line-height')
  assert.match(maskedHeadingStyles, /linear-gradient\(135deg,\s*#ffffff\s+0%,\s*#dff7ff\s+42%,\s*#64aeff\s+100%\)/, 'Masked title should use the reference blue gradient')
})

test('masked heading reserves enough line box height for the final glyph row', () => {
  assert.match(heroSource, /lineHeight=\{1\.06\}/, 'Hero should use the MaskedHeading reference line height')
  assert.match(globalStyles, /\.hero__masked-heading\s*\{[^}]*line-height:\s*1\.06/, 'CSS should preserve the full glyph line box')
  assert.match(globalStyles, /\.hero__masked-heading\s*\{[^}]*line-height:\s*1\.06[^}]*\}/, 'mobile title should retain a complete final row')
})

test('short desktop viewports scale the hero title so every line stays visible', () => {
  assert.match(globalStyles, /@media \(max-height:\s*640px\) and \(min-width:\s*901px\)[\s\S]*?\.hero__masked-heading\s*\{[^}]*font-size:[^}]*!important/, 'short desktop screens should reduce the title size')
  assert.match(globalStyles, /@media \(max-height:\s*640px\) and \(min-width:\s*901px\)[\s\S]*?\.hero__body\s*\{[^}]*padding-top:/, 'short desktop screens should tighten hero spacing')
})

test('portfolio motion is orchestrated by GSAP and ScrollTrigger', () => {
  assert.match(motionHookSource, /from ['"]gsap['"]/, 'motion controller should import GSAP')
  assert.match(motionHookSource, /ScrollTrigger/, 'motion controller should use ScrollTrigger')
  assert.match(motionHookSource, /gsap\.context/, 'motion controller should scope animation cleanup')
  assert.match(motionHookSource, /gsap\.matchMedia/, 'motion controller should define responsive motion')
  assert.match(motionHookSource, /prefers-reduced-motion:\s*reduce/, 'motion controller should respect reduced motion')
})

test('opening animation has a dedicated overlay and a single app-level controller', () => {
  assert.match(openingSource, /opening-overlay__panel/, 'opening should include a full-screen panel')
  assert.match(openingSource, /opening-overlay__line/, 'opening should include a graphic progress line')
  assert.match(appSource, /usePortfolioMotion/, 'App should own the single motion controller')
  assert.match(appSource, /<OpeningOverlay\s*\/>/, 'App should render the opening stage once')
  assert.doesNotMatch(appSource, /new IntersectionObserver/, 'legacy section observers should be removed')
})

test('page sections expose stable motion markers', () => {
  assert.match(navigationSource, /data-motion-nav/, 'navigation should expose its opening target')
  assert.match(heroSource, /data-motion-hero-title/, 'Hero should expose a title reveal target')
  assert.match(aboutSource, /data-motion-section/, 'About should expose a section trigger')
  assert.match(workSource, /data-motion-card/, 'Work should expose staggered cards')
  assert.match(capabilitiesSource, /data-motion-card/, 'Capabilities should expose staggered cards')
  assert.match(contactSource, /data-motion-contact-wipe/, 'Contact should expose its color wipe')
})

test('motion styling includes opening, reveal, and reduced-motion contracts', () => {
  assert.match(tokenStyles, /--duration-opening:/, 'tokens should define the complete opening duration')
  assert.match(globalStyles, /\.opening-overlay/, 'global styles should define the opening stage')
  assert.match(globalStyles, /\.motion-clip/, 'global styles should define reusable motion clipping')
  assert.match(globalStyles, /prefers-reduced-motion:\s*reduce/, 'CSS should expose a reduced-motion fallback')
})

test('below-fold images defer loading and expose responsive sources', () => {
  assert.match(aboutSource, /loading="lazy"/, 'portrait should not compete with hero resources')
  assert.match(aboutSource, /decoding="async"/, 'portrait decoding should stay off the critical path')
  assert.match(workSource, /loading="lazy"/, 'project images should load near the viewport')
  assert.match(workSource, /decoding="async"/, 'project image decoding should stay off the critical path')
  assert.match(workSource, /fetchPriority="low"/, 'project images should use low network priority')
  assert.match(workSource, /srcSet=/, 'project images should expose responsive candidates')
  assert.match(workSource, /sizes=/, 'project images should tell the browser their rendered size')
})

test('project image URLs are assigned only when cards approach the viewport', () => {
  assert.match(workSource, /new IntersectionObserver/, 'project images should use an explicit viewport boundary')
  assert.match(workSource, /rootMargin:\s*['"]600px 0px['"]/, 'project images should preload shortly before reveal')
  assert.match(workSource, /shouldLoad\s*\?/, 'remote image URLs should be gated by visibility')
})

test('WebGL background limits GPU work and releases its context', () => {
  assert.match(grainientSource, /maxDpr/, 'WebGL should cap its drawing-buffer pixel ratio')
  assert.match(grainientSource, /targetFps/, 'the soft shader should not render at an unnecessary 60fps')
  assert.match(grainientSource, /prefers-reduced-motion:\s*reduce/, 'WebGL should render a static frame for reduced motion')
  assert.match(grainientSource, /WEBGL_lose_context/, 'WebGL resources should be explicitly released on unmount')
})

test('masked heading pauses ambient rendering outside the active viewport', () => {
  assert.match(maskedHeadingSource, /visibilitychange/, 'ambient heading motion should pause in hidden tabs')
  assert.match(maskedHeadingSource, /prefers-reduced-motion:\s*reduce/, 'ambient heading motion should respect reduced motion')
  assert.match(maskedHeadingSource, /visible\s*\?\s*maybeStart\(\)\s*:\s*stop\(\)/, 'ambient heading motion should pause offscreen')
})

test('first load discovers fonts early without a CSS import waterfall', () => {
  assert.doesNotMatch(globalStyles, /@import\s+url\(/, 'global CSS should not start a late font stylesheet request')
  assert.match(indexSource, /rel="preconnect" href="https:\/\/fonts\.gstatic\.com"/, 'font origin should be preconnected')
  assert.match(indexSource, /family=Manrope/, 'the display font should still be requested')
  assert.doesNotMatch(indexSource, /family=DM\+Mono/, 'unused DM Mono weights should not be downloaded')
})
