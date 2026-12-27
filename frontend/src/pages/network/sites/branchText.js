export const MODEL_HINTS = {
  flat: 'Một switch, mọi máy nối thẳng vào switch. Hợp văn phòng nhỏ dưới 12 máy.',
  two_tier: 'Một collapsed core nối router và các switch truy cập. Mô hình phổ biến của chi nhánh vừa.',
  three_tier: 'Hai core, hai distribution và các switch truy cập, có đường dự phòng chạy RSTP (hội tụ trong vài giây khi dựng).',
  sdn: 'Switch nối ONOS, intent đẩy luật qua controller như chi nhánh SDN CN5.',
}

// Danh sách đường WAN của chi nhánh dạng "MPLS 20 Mbps · Internet 50 Mbps"
export function wanText(wans, labels) {
  return Object.entries(wans ?? {})
    .map(([w, p]) => `${labels?.[w] ?? w} ${p.bw} Mbps`)
    .join(' · ')
}

// Mô tả quy mô LAN: "Two-Tier · 2 switch truy cập × 3 máy"
export function lanText(spec, models) {
  if (!spec) return '—'
  const label = models?.find((m) => m.id === spec.lan_model)?.label ?? spec.lan_model
  return spec.lan_model === 'flat' ? `${label} · ${spec.per_access} máy` : `${label} · ${spec.access} switch truy cập × ${spec.per_access} máy`
}
