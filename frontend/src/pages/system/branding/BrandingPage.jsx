import { useRef, useState } from 'react'
import BrandMark from '../../../components/ui/BrandMark'
import ConfirmModal from '../../../components/ui/ConfirmModal'
import Icon from '../../../components/ui/Icon'
import { toast } from '../../../components/ui/toast'
import { Card, SettingsPage } from '../../../components/ui/Settings'
import { brandingUrl, resetBranding, saveBrandingText, uploadBranding } from '../../../api/branding'
import { useAuth } from '../../../auth/useAuth'
import { SITE_NAME } from '../../../config/site'
import { setBranding, useBranding } from '../../../data/branding'
import { fmtTime } from '../../../utils/format'
import { prepareImage } from '../../../utils/image'
import './BrandingPage.css'

const SPECS = {
  logo: {
    title: 'Biểu tượng cạnh tên hệ thống',
    desc: `Ô vuông cạnh chữ "${SITE_NAME}" ở góc trên menu trái và trên trang đăng nhập`,
    rule: 'PNG, JPG hoặc WebP: thu vào khung vuông 128 px, giữ nguyên tỉ lệ, phần thừa trong suốt. GIF tối đa 1 MB, giữ chuyển động',
    hint: 'Nên dùng ảnh vuông, nền trong suốt',
    image: { mode: 'contain', size: 128, gifMax: 1024 * 1024 },
  },
  cover: {
    title: 'Ảnh bìa trang đăng nhập',
    desc: 'Nửa trái trang đăng nhập, thay cho hình sơ đồ mạng mặc định',
    rule: 'PNG, JPG hoặc WebP: thu nhỏ còn cạnh dài tối đa 1920 px. GIF tối đa 5 MB, giữ chuyển động',
    hint: 'Nên dùng ảnh ngang, rộng từ 1280 px; tên hệ thống và dòng giới thiệu (nếu có) hiện đè lên phần trên và dưới ảnh',
    image: { mode: 'fit', size: 1920, gifMax: 5 * 1024 * 1024 },
  },
}

const TITLE_MAX = 80
const TEXT_MAX = 300

// Xem trước biểu tượng ở hai chỗ hiện: menu trái và trang đăng nhập
function LogoPreview() {
  return (
    <div className="brand-preview">
      <figure>
        <div className="brand-preview-nav"><BrandMark /><span>{SITE_NAME}</span></div>
        <figcaption>Menu trái</figcaption>
      </figure>
      <figure>
        <div className="brand-preview-login"><BrandMark /><span>{SITE_NAME}</span></div>
        <figcaption>Trang đăng nhập</figcaption>
      </figure>
    </div>
  )
}

// Xem trước nửa trái trang đăng nhập với ảnh bìa đang dùng và dòng giới thiệu
function CoverPreview({ version, title, text }) {
  return (
    <figure className="cover-preview">
      <div className={'cover-preview-box' + (version ? ' has-cover' : '') + (title || text ? '' : ' no-text')}
        style={version ? { backgroundImage: `url(${brandingUrl('cover', version)})` } : undefined}>
        <div className="cover-preview-brand"><BrandMark /><span>{SITE_NAME}</span></div>
        {!version && <span className="cover-preview-default"><Icon name="topology" size={28} />Hình sơ đồ mạng mặc định</span>}
        <div className="cover-preview-text">
          {title && <b>{title}</b>}
          {text && <p>{text}</p>}
        </div>
      </div>
      <figcaption>Nửa trái trang đăng nhập</figcaption>
    </figure>
  )
}

// Thẻ đổi một loại ảnh: xem trước, thông tin, chọn ảnh mới, dùng lại ảnh mặc định
function ImageCard({ kind, version, title, text, allowed }) {
  const spec = SPECS[kind]
  const input = useRef(null)
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const run = async (fn, msg) => {
    setBusy(true)
    try {
      setBranding(await fn())
      toast(msg)
    } catch (e) {
      toast(e.message, 'error')
    }
    setBusy(false)
  }
  const pick = (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (file) run(async () => uploadBranding(kind, await prepareImage(file, spec.image)), `Đã đổi ${spec.title.toLowerCase()}`)
  }
  const actions = allowed && (
    <div className="brand-actions">
      <input ref={input} type="file" accept="image/png,image/jpeg,image/webp,image/gif" hidden onChange={pick} />
      <button type="button" className="btn" disabled={busy} onClick={() => input.current?.click()}>
        <Icon name="upload" size={16} />{busy ? 'Đang lưu...' : 'Chọn ảnh'}
      </button>
      <button type="button" className="btn btn-ghost" disabled={busy || !version} onClick={() => setConfirm(true)}>
        <Icon name="refresh" size={16} />Dùng ảnh mặc định
      </button>
    </div>
  )
  return (
    <Card title={spec.title} desc={spec.desc} action={actions}>
      <div className="brand-card">
        {kind === 'logo' ? <LogoPreview /> : <CoverPreview version={version} title={title} text={text} />}
        <dl className="kv brand-kv">
          <dt>Đang dùng</dt>
          <dd>{version ? 'Ảnh đã tải lên' : 'Ảnh mặc định của hệ thống'}</dd>
          <dt>Đổi lúc</dt>
          <dd>{version ? fmtTime(version) : '—'}</dd>
          <dt>Định dạng nhận</dt>
          <dd>{spec.rule}</dd>
          <dt>Gợi ý</dt>
          <dd>{spec.hint}</dd>
        </dl>
      </div>
      {confirm && (
        <ConfirmModal title="Dùng ảnh mặc định" confirmLabel="Dùng ảnh mặc định" danger={false}
          message={`Bỏ ${spec.title.toLowerCase()} đã tải lên và hiện lại ảnh mặc định? Muốn dùng lại ảnh cũ thì phải tải lên lần nữa.`}
          onClose={() => setConfirm(false)}
          onConfirm={() => { setConfirm(false); run(() => resetBranding(kind), `Đã dùng lại ${spec.title.toLowerCase()} mặc định`) }} />
      )}
    </Card>
  )
}

// Thẻ sửa dòng giới thiệu trang đăng nhập: xem trước ngay khi gõ, để trống cả hai ô thì không hiện
function TextCard({ cover, title, text, allowed }) {
  const [draft, setDraft] = useState({ title, text })
  const [busy, setBusy] = useState(false)
  const changed = draft.title.trim() !== title || draft.text.trim() !== text
  const set = (k) => (e) => setDraft({ ...draft, [k]: e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    try {
      setBranding(await saveBrandingText(draft.title.trim(), draft.text.trim()))
      toast('Đã lưu dòng giới thiệu trang đăng nhập')
    } catch (err) {
      toast(err.message, 'error')
    }
    setBusy(false)
  }
  return (
    <Card title="Dòng giới thiệu trang đăng nhập" desc="Chữ ở góc dưới nửa trái trang đăng nhập. Để trống cả hai ô thì trang đăng nhập không hiện dòng nào">
      <div className="brand-card">
        <CoverPreview version={cover} title={draft.title} text={draft.text} />
        <form className="brand-text" onSubmit={submit}>
          <div className="field">
            <label htmlFor="brand-title">Tiêu đề</label>
            <input id="brand-title" className="input" maxLength={TITLE_MAX} value={draft.title} disabled={!allowed} onChange={set('title')} />
            <span className="field-hint">{draft.title.length}/{TITLE_MAX} ký tự</span>
          </div>
          <div className="field">
            <label htmlFor="brand-text">Mô tả</label>
            <textarea id="brand-text" className="input" rows={4} maxLength={TEXT_MAX} value={draft.text} disabled={!allowed} onChange={set('text')} />
            <span className="field-hint">{draft.text.length}/{TEXT_MAX} ký tự</span>
          </div>
          {allowed && (
            <div className="brand-actions">
              <button type="submit" className="btn" disabled={busy || !changed}>{busy ? 'Đang lưu...' : 'Lưu'}</button>
              <button type="button" className="btn btn-ghost" disabled={busy || !changed} onClick={() => setDraft({ title, text })}>Bỏ thay đổi</button>
            </div>
          )}
        </form>
      </div>
    </Card>
  )
}

// Hệ thống › Tùy chỉnh giao diện: chỉ Super Admin đổi được biểu tượng, ảnh bìa và dòng giới thiệu trang đăng nhập
export default function BrandingPage() {
  const { user } = useAuth()
  const { logo, cover, title, text } = useBranding()
  const allowed = user?.role === 'super_admin'
  return (
    <SettingsPage>
      {!allowed && <p className="demo-note">Bạn chỉ xem được. Nhờ <b>Super Admin</b> thay đổi.</p>}
      <ImageCard kind="logo" version={logo} allowed={allowed} />
      <ImageCard kind="cover" version={cover} title={title} text={text} allowed={allowed} />
      <TextCard key={JSON.stringify([title, text])} cover={cover} title={title} text={text} allowed={allowed} />
    </SettingsPage>
  )
}
