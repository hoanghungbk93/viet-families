# packages/lunar

Bộ test vector âm lịch Việt Nam (UTC+7) dùng chung cho bản Python (`apps/api/app/services/lunar.py`) và bản TypeScript sau này.

## Nguồn của `vectors.json`

- Nguồn: bảng lịch năm đã công bố tại https://www.xemlicham.com/am-lich/nam/<năm> (mỗi trang là bảng từng ngày dương kèm ngày âm, có ghi "(nhuận)"), tải ngày 2026-12-07, các năm 1900–2100 (201 trang, đủ cả khoảng).
- Nguồn ưu tiên là trang Hồ Ngọc Đức (https://www.informatik.uni-leipzig.de/~duc/amlich/), nhưng ngày 2026-12-07 trang trả 404 cho mọi đường dẫn (bản lưu web.archive.org trả 429). Vì vậy dùng nguồn trên. Đây không phải bản chính thức của Hồ Ngọc Đức; nếu sau này tìm lại được trang gốc, nên đối chiếu thêm.
- Các giá trị bắt buộc trong brief (Tết 1985, 2007, 2020, 2023–2027; nhuận 2020→4, 2023→2, 2025→6, 2028→5) đều khớp với nguồn.
- Cách trích: `tools/extract_xemlicham.py` chỉ đọc (parse) các file HTML đã tải về, không chạy gì từ chúng; nó ghép 73414 ngày dương 1900-01-01..2100-12-31 với ngày/tháng/năm âm, kiểm tra các ngày dương liên tục. Từ bảng đó chọn ra: Tết 1985–2040 (ngày 1/1 không nhuận), tháng nhuận 2000–2040, 75 cặp ngày (mỗi 4 năm một ngày chọn ngẫu nhiên hạt 6, nhiều ngày rơi vào tháng nhuận, vài ngày đặc biệt), và các tháng 29 ngày (độ dài tháng = ngày âm lớn nhất của tháng đó trong bảng) trong 2000–2040. Không giá trị nào do code của dự án tính ra.

## Dạng file

`{"tet": {"1985": "1985-01-21"}, "leap": {"2000": null|int}, "pairs": [{"solar","day","month","year","leap"}], "short_months": [{"year","month","leap"}]}`

## Ghi chú đối chiếu toàn bảng

Đã so toàn bộ 73414 ngày của nguồn (1900-01-01..2100-12-31, bỏ 30 ngày đầu thuộc năm âm 1899) với bản Python (UTC+7): khớp 100% trong 1968–2053; lệch 927 ngày ở các năm 1903–1967 (nguồn có vẻ dùng múi giờ khác trước 1968) và 2054, 2072–2073, 2077 (điểm sóc sát nửa đêm, sai khác độ chính xác thuật toán). Các cặp trong `vectors.json` được chọn ngẫu nhiên từ bảng, không lọc theo kết quả code, và đều khớp.
