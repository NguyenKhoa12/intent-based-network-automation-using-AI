import Modal from './Modal'

// Hộp xác nhận trước khi xóa / thao tác khó hoàn tác
export default function ConfirmModal({ title = 'Xác nhận', message, confirmLabel = 'Xóa', danger = true, onConfirm, onClose }) {
  return (
    <Modal title={title} onClose={onClose}>
      <div className="modal-body">
        <p style={{ marginBottom: 12 }}>{message}</p>
      </div>
      <div className="modal-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose}>Hủy</button>
        <button
          type="button"
          className={'btn' + (danger ? ' btn-danger' : '')}
          onClick={() => {
            onConfirm()
            onClose()
          }}
        >
          {confirmLabel}
        </button>
      </div>
    </Modal>
  )
}
