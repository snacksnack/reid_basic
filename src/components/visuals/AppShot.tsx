import './AppShot.css'

interface AppShotProps {
  src: string
  alt: string
  caption: string
}

// A screenshot of a live app whose UI visitors can't reach themselves (the
// Program Copilot sits behind sign-in). Clicking opens the full-size image.
export default function AppShot({ src, alt, caption }: AppShotProps) {
  return (
    <figure className="ash">
      <a className="ash-link" href={src} target="_blank" rel="noreferrer noopener">
        <img className="ash-img" src={src} alt={alt} loading="lazy" decoding="async" />
      </a>
      <figcaption className="ash-caption">{caption}</figcaption>
    </figure>
  )
}
