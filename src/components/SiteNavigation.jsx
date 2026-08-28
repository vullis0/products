import { ArrowUpRight } from 'lucide-react'
import { portfolioContent as content } from '../data/content.js'

export function SiteNavigation() {
  const { brand, nav } = content

  return (
    <header className="topbar" data-motion-nav>
      <a className="brand-lockup" href="#top" aria-label="返回首页">
        <span className="brand-lockup__mark">{brand.mark}</span>
        <span className="brand-lockup__role">{brand.role}</span>
      </a>
      <nav className="topnav" aria-label="主导航">
        {nav.map((item) => <a key={item.href} href={item.href}>{item.label}</a>)}
      </nav>
      <a className="outline-button" href="#contact">LET&apos;S TALK <ArrowUpRight size={15} /></a>
    </header>
  )
}
