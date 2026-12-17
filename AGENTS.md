# DFlow

- Đầu mỗi phiên, đọc mục **Quy ước làm việc với người dùng** ở đầu `CLAUDE.md` và các mục mới nhất trong **Nhật ký** ở cuối file. Khi cần, tra thêm **Chạy**, **Chỗ cần biết trong code** và các ghi chú liên quan đến việc đang làm.
- Khi tiếp tục việc của agent khác, kiểm tra `git status --short`, `git diff HEAD` và Nhật ký để xác định phần đã làm, phần còn dở và những gì đã kiểm thử. Nếu ghi chú cũ mâu thuẫn với code hoặc commit mới, đối chiếu trước khi sửa tiếp. Giữ các thay đổi có sẵn của người dùng hoặc agent kia.
- Sau khi sửa hoặc trước khi bàn giao việc đang dở, thêm một mục vào **Nhật ký** trong `CLAUDE.md`: ngày, việc đã làm, file chính, kết quả kiểm thử thực tế và bước tiếp theo nếu còn. Claude, Gemini và Codex dùng chung Nhật ký này.
- Repo anh em `../video-autopilot` gọi HTTP API của DFlow (`:8434`, xem `../video-autopilot/src/video_autopilot/adapters/dflow.py`). Nếu sửa route mà `video-autopilot` phụ thuộc (`/api/account`, `/api/boards`, `/api/cut`, `/api/dub`, `/api/edit`, `/api/grab`…), kiểm tra tương thích hoặc mở folder workspace ở thư mục cha để sửa đồng bộ cả hai repo.
- Trao đổi ngắn gọn bằng tiếng Việt. UI dùng tiếng Việt, prompt tạo ảnh/video dùng tiếng Anh. Tên sản phẩm hiển thị là **DFlow**, tên nội bộ là `flowboard`. Chỉ commit hoặc push khi người dùng yêu cầu.
