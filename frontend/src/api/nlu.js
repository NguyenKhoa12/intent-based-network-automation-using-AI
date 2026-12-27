import { del, post, put, request } from './http'

// Cài đặt bộ hiểu câu / LLM
export const getNluSettings = () => request('/api/settings/nlu')
// Lưu cài đặt bộ hiểu câu / LLM
export const saveNluSettings = (body) => put('/api/settings/nlu', body)
// Danh sách model của máy chủ LLM
export const listLlmModels = (body) => post('/api/settings/nlu/models', body)
// Thử gọi LLM với cài đặt đang nhập
export const testLlm = (body) => post('/api/settings/nlu/test', body)

// Tập câu kiểm tra do người viết (lưu ở máy chạy backend, test_set_nguoi.jsonl)
export const getTestSet = () => request('/api/settings/nlu/testset')
// Thêm câu vào tập kiểm tra
export const addTestItem = (body) => post('/api/settings/nlu/testset', body)
// Xóa câu khỏi tập kiểm tra
export const deleteTestItem = (id) => del(`/api/settings/nlu/testset/${encodeURIComponent(id)}`)
// Gợi ý đáp án đúng cho câu kiểm tra
export const suggestTestItem = (body) => post('/api/settings/nlu/testset/suggest', body)
// Bắt đầu chấm tập kiểm tra
export const startTestEval = (body) => post('/api/settings/nlu/testset/eval', body)
// Tiến độ / kết quả chấm tập kiểm tra
export const getTestEval = () => request('/api/settings/nlu/testset/eval')
