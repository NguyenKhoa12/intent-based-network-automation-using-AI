import { useAvatarImage, useAvatarVersions } from '../../data/avatars'
import '../../styles/avatar.css'

// Ảnh đại diện tròn của một tài khoản (GIF vẫn chuyển động); chưa có ảnh thì hiện hình người mặc định
export default function Avatar({ username, version, size }) {
  const versions = useAvatarVersions(version === undefined && !!username)
  const v = version !== undefined ? version : versions?.[username?.toLowerCase()]
  const url = useAvatarImage(username, v)
  return (
    <span className={'avatar' + (size ? ` avatar-${size}` : '') + (url ? '' : ' avatar-default')} aria-hidden="true">
      {url ? (
        <img src={url} alt="" draggable="false" />
      ) : (
        <svg viewBox="0 0 40 40" focusable="false">
          <circle cx="20" cy="15.5" r="7" />
          <path d="M5.5 40c0-8.2 6.5-13.6 14.5-13.6S34.5 31.8 34.5 40z" />
        </svg>
      )}
    </span>
  )
}
