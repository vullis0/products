import { useRef } from 'react'
import { HeroSection } from './components/HeroSection.jsx'
import { AboutSection } from './components/AboutSection.jsx'
import { WorkSection } from './components/WorkSection.jsx'
import { CapabilitiesSection } from './components/CapabilitiesSection.jsx'
import { ContactSection } from './components/ContactSection.jsx'
import { OpeningOverlay } from './components/OpeningOverlay.jsx'
import { SiteNavigation } from './components/SiteNavigation.jsx'
import { usePortfolioMotion } from './hooks/usePortfolioMotion.js'

export default function App() {
  const rootRef = useRef(null)
  usePortfolioMotion(rootRef)

  return (
    <div ref={rootRef} className="portfolio-root">
      <OpeningOverlay />
      <main>
        <SiteNavigation />
        <HeroSection />
        <AboutSection />
        <WorkSection />
        <CapabilitiesSection />
        <ContactSection />
      </main>
    </div>
  )
}
