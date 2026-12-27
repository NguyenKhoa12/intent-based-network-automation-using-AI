import { brandingUrl } from '../../api/branding'
import { useBranding } from '../../data/branding'

// Dấu hiệu của sản phẩm: logo Super Admin đã tải lên; chưa có thì ô vuông màu nhấn với một nút mạng nối ba thiết bị
export default function BrandMark() {
  const { logo } = useBranding()
  if (logo) return <img className="brand-mark brand-logo" src={brandingUrl('logo', logo)} alt="" aria-hidden="true" />
  return (
    <span className="brand-mark" aria-hidden="true">
      <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round">
        <path d="M8 8V3M8 8l-4.5 3.5M8 8l4.5 3.5" fill="none" />
        <circle cx="8" cy="8" r="2.2" stroke="none" />
        <circle cx="8" cy="2.6" r="1.7" stroke="none" />
        <circle cx="3" cy="12" r="1.7" stroke="none" />
        <circle cx="13" cy="12" r="1.7" stroke="none" />
      </svg>
    </span>
  )
}
