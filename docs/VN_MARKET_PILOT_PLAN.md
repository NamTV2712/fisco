# FiSco Việt Nam — từ báo cáo gốc đến câu trả lời kiểm tra được

**Đề xuất ngày 01/12/2026, đối chiếu mã nguồn tại `882619f`.** Bắt đầu bằng ba việc mà một người ngoài có thể tự kiểm tra trong vài phút. Hỏi quy mô nhân sự FPT, mở đúng đoạn trong PDF. Hỏi thu nhập bình quân tại Vietcombank, thấy đúng đối tượng và đơn vị. Đổi ngày tra cứu của SSI, thấy hồ sơ bán niên soát xét chỉ xuất hiện sau ngày công bố. Ba việc này dùng chung một đường xử lý dữ liệu và cho thấy được năng lực thiết kế hệ thống, xử lý tài liệu, đánh giá mô hình và vận hành của người xây.

**Việc đã kiểm tra trong lần nghiên cứu này:** tải bốn PDF từ chính doanh nghiệp, tính SHA-256 trên toàn tệp, đếm trang và thử trích văn bản gốc ở các trang chỉ định. Danh mục CSV có thể mở bằng Excel hoặc dùng để tải lại. Bốn nguồn đều thuộc nhóm phát triển công khai. Các chỉ tiêu nghiệm thu, lịch và chi phí bên dưới là đề xuất cho pilot. Kết quả kiểm định SEC hiện có thuộc bộ câu hỏi Mỹ. [Danh mục bốn nguồn](examples/vn_pilot_sources.csv) · [Kết quả pilot SEC](FINAL_PILOT_QUALIFICATION_REPORT.md)

## Thứ tự nên làm

| Mốc đề xuất | Đầu ra để người dùng hoặc nhà tuyển dụng tự kiểm tra |
|---|---|
| Tuần đầu | Demo FPT và Vietcombank. Người xem hỏi một câu tiếng Việt, thấy đáp án kèm kỳ, phạm vi, đơn vị rồi mở đúng đoạn PDF trong 90 giây. Thêm một câu về lương theo chức danh để minh họa trường hợp thiếu dữ liệu. |
| Tuần 2–3 | Dùng cặp SSI để thử OCR một bảng, hiển thị vùng ảnh gốc và so bản nộp quý với bản soát xét theo ngày chốt. Đọc tay ít nhất 50 ô. Đối với mỗi chênh lệch, giữ hai ô nguồn và phép trừ Decimal. |
| Sau demo | Mở rộng có chọn lọc sang 6–12 doanh nghiệp, gồm hồ sơ scan, báo cáo riêng, hồ sơ 2026 và các ngành khác nhau. Thêm tải PDF riêng, thuyết minh và tra cứu nguồn. Chấm mù theo doanh nghiệp trước khi thêm OCR đám mây hoặc reranker. |
| Pilot | Cho HR tuyển dụng xem bản demo ngắn và cho HR nghiệp vụ đối chiếu trực tiếp với cách mở PDF thủ công. Đo thời gian tìm đúng nguồn, tỷ lệ hoàn tất và lỗi hiểu phạm vi. Cho người phỏng vấn kỹ thuật xem sơ đồ, một lỗi OCR có ảnh, số đo chất lượng/chi phí và bản chạy lại. [Ví dụ năng lực AI Engineer trong tin tuyển tại Việt Nam](https://www.techcombankjobs.com/job/TP_-Ha-Noi-Expert%2C-AI-Engineer-%28Techcom-Insurance%29/61107844/) |

**Đánh giá đầu tiên.** Viết trước 20 câu, gồm 6 câu HR, 6 câu số liệu, 4 câu so phiên bản và 4 câu thiếu căn cứ. Gắn đáp án hoặc trạng thái đúng với trang/ô, kỳ, đơn vị và phạm vi. Tập này dùng phát triển. Tập chấm mù giữ toàn bộ phiên bản của một doanh nghiệp cùng nhau, do người thứ hai gán nhãn hoặc đối chiếu. Báo số câu đúng có nguồn trên tổng câu có thể trả lời, số câu gắn `VERIFIED` sai trên tổng câu đã gắn nhãn này, số từ chối đúng, Recall@5 theo trang, p95 và chi phí mỗi câu đúng. So baseline đọc chữ + tìm từ khóa với OCR cục bộ và đọc lại đúng vùng trên cùng câu hỏi. Mục tiêu 0 lần xác minh sai phải đi cùng độ phủ và mẫu số.

**Sáu phép đối chiếu đầu tiên.** Với mẫu doanh nghiệp thông thường theo TT200, B01 có `270 = 100 + 200`, `270 = 300 + 400`. B02 có `10 = 01 − 02`, `20 = 10 − 11`. B03 có `50 = 20 + 30 + 40`, `70 = 60 + 50 + 61`. So cùng biểu mẫu, kỳ, phạm vi và đơn vị. Dùng khoảng làm tròn theo đơn vị hiển thị của từng số hạng. Hai lỗi OCR bù trừ vẫn có thể làm bảng cân. Để xét `VERIFIED`, từng con số còn phải khớp ảnh ô nguồn, nhãn, cột kỳ và yêu cầu người dùng. Khi chưa phân xử được, trả phần có căn cứ và nêu ô phải soát. [Biểu mẫu TT200](https://congbao.chinhphu.vn/tai-ve-van-ban-so-200-2014-tt-btc-6697-3553?format=pdf#page=48)

**Mở rộng theo chế độ kế toán.** Với doanh nghiệp thuộc phạm vi áp dụng, TT99 dùng cho năm tài chính bắt đầu từ hoặc sau 01/01/2026. BCTC hợp nhất bán niên 2026 của CII có thuyết minh áp dụng TT99 và TT43, thích hợp để kiểm tra việc chuyển mẫu. Với ngân hàng, lập bộ quy tắc riêng cho thu nhập lãi thuần, dư nợ và nợ xấu theo QĐ16/2007 cùng các sửa đổi như TT49/2014 và TT27/2021. Với chứng khoán, đối chiếu TT210/2014 và phụ lục sửa bởi TT334/2016 khi đọc FVTPL, cho vay margin và môi giới. Với SME, đọc chế độ ghi trên hồ sơ. Khi so hai bản, tách chênh lệch số học, lý do doanh nghiệp công bố, ý kiến kiểm toán và đoạn nhấn mạnh. [TT99](https://congbao.chinhphu.vn/van-ban/thong-tu-so-99-2025-tt-btc-46529/59652.htm) · [Thuyết minh CII](https://owa.hnx.vn/ftp/cims/2026/8_W5/000000016810076_VI_BaoCaoTaiChinh_6T_2026_HopNhat.pdf#page=18) · [TT49 ngân hàng](https://congbao.chinhphu.vn/van-ban/thong-tu-so-49-2014-tt-nhnn-5158/2475.htm) · [TT27 ngân hàng](https://congbao.chinhphu.vn/van-ban/thong-tu-so-27-2021-tt-nhnn-36546/39416.htm) · [TT334 chứng khoán](https://vanban.chinhphu.vn/default.aspx?docid=189156&pageid=27160)

## 1. Bộ dữ liệu có thể bắt đầu ngay

| Nguồn và ngày công bố tại Việt Nam | Kiểm tra trên tệp tải từ doanh nghiệp | Công việc đầu tiên |
|---|---|---|
| FPT, BCTN 2024, 02/04/2025 | 213 trang. Trang PDF **123** có thông tin 54.687 nhân sự toàn Tập đoàn tại 31/12/2024. Trang 1 trả về 0 ký tự, trang 123 trả về 2.241 ký tự sau chuẩn hóa khoảng trắng. | Dùng câu hỏi “Cuối năm 2024, toàn Tập đoàn FPT có bao nhiêu nhân sự?” Lưu số người, thời điểm và phạm vi. Gắn kết luận với phần nhân sự của BCTN. [Trang IR FPT](https://fpt.com/vi/nha-dau-tu/bao-cao-thuong-nien) · [PDF, trang 123](https://fpt.com/api/download?url=%2Fapi%2Fmedia%2Fbao_cao_thuong_nien_fpt_2024_883024f1dd.pdf#page=123) |
| Vietcombank, BCTN 2024, 17/04/2025 | 106 trang PDF. Trang **58** nêu mức thu nhập bình quân của cán bộ Vietcombank năm 2024, tương đương **38 triệu đồng/tháng**. Giữ nhãn “thu nhập bình quân” và phạm vi theo lời công bố. | Tạo một câu hỏi có đáp án và một câu hỏi về lương cơ bản của vị trí cụ thể. Câu sau cần dữ liệu chi tiết hơn số bình quân của ngân hàng. [Thông báo công bố](https://vietcombank.com.vn/-/media/Project/VCB-Sites/VCB/Nha-Dau-tu/Files/Cong-bo-thong-tin/Thong-tin-cong-bo/2025/20250417---VCB---CBTT-Bao-cao-thuong-nien-nam-2024.pdf?ts=00010101000000) · [PDF, trang 58](https://www.vietcombank.com.vn/-/media/Project/VCB-Sites/VCB/Nha-Dau-tu/Files/BC-dinh-ky/BC-thuong-nien/2024/VN_VCB-Annual-Report-2024_Full_250426_FN_compressed.pdf#page=58) |
| SSI, BCTC hợp nhất quý II/2024, 25/07/2024 | 74 trang. Năm trang PDF 1, 2, 5, 10, 20 đều cho 0 ký tự với `pypdf`. | Lấy bản nộp quý II làm ứng viên cho các cột số cuối kỳ và lũy kế sáu tháng. Đọc tiêu đề từng cột trước khi so sánh. [Thông báo và bản đính kèm](https://www.ssi.com.vn/quan-he-nha-dau-tu/cong-bo-thong-tin/chi-tiet/cong-bo-bao-cao-tai-chinh-hop-nhat-quy-2-nam-2024) |
| SSI, BCTC hợp nhất soát xét bán niên 2024, 14/08/2024 | 97 trang. Cũng 0 ký tự ở năm trang lấy mẫu trên. Cùng thông báo còn có tệp báo cáo riêng và tệp tỷ lệ an toàn tài chính. | Chọn đúng tệp hợp nhất. Dùng hai ngày chốt **01/08** và **15/08/2024** để kiểm định lựa chọn phiên bản. Chênh lệch từng dòng cần hai ô nguồn. [Thông báo và bản đính kèm](https://www.ssi.com.vn/quan-he-nha-dau-tu/cong-bo-thong-tin/chi-tiet/cong-bo-bctc-rieng-bctc-hop-nhat-va-bao-cao-ty-le-attc-soat-xet-ban-nien-2024) |

Số trang trong bảng là thứ tự trang PDF bắt đầu từ 1. CSV lưu cả số byte, hash đủ 64 ký tự, các trang đã thử và số ký tự trích được. Kết quả SSI đủ để ưu tiên thử OCR trên các trang mẫu. Tỷ lệ trang scan của cả thị trường, tốc độ một giây/trang và tỷ lệ tái sử dụng 85% đều cần đo. Đặc biệt, trang bìa FPT cho 0 ký tự trong một tệp có nhiều trang văn bản tốt. Quyết định OCR phải ở cấp trang hoặc vùng. [Dữ liệu phép thử](examples/vn_pilot_sources.csv)

### Tải thử từ thư mục gốc của repo

Đoạn PowerShell sau lấy một PDF công khai, so hash với bản đã khảo sát rồi lưu vào cache cục bộ. Đổi `source_id` để thử một dòng khác. Khi trang IR đổi đường dẫn, tìm lại tệp từ thông báo trong CSV và lưu phiên bản có hash mới vào một dòng mới.

```powershell
$doc = Import-Csv 'docs/examples/vn_pilot_sources.csv' |
    Where-Object source_id -eq 'SSI_2024H1_REVIEWED'
$dir = New-Item -ItemType Directory -Force -Path '.local/vn-pilot/raw'
$pdf = Join-Path $dir.FullName ($doc.content_sha256 + '.pdf')
if (Test-Path -LiteralPath $pdf) {
    if ((Get-FileHash -LiteralPath $pdf -Algorithm SHA256).Hash -ne $doc.content_sha256) {
        throw 'Hash trong cache sai.'
    }
} else {
    $part = Join-Path $dir.FullName ([guid]::NewGuid().ToString('N') + '.part')
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $doc.pdf_url -OutFile $part -ErrorAction Stop
        if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $doc.content_sha256) {
            throw 'Nguồn trả về phiên bản khác. Kiểm tra trang công bố trước khi nhập.'
        }
        Move-Item -LiteralPath $part -Destination $pdf -ErrorAction Stop
    } finally {
        if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part }
    }
}
Get-Item -LiteralPath $pdf | Select-Object Name, Length
```

## 2. Lấy dữ liệu và giữ được lịch sử công bố

Quy chế IDS năm 2025 từng nêu biểu mẫu Excel hoặc XBRL và tệp đính kèm PDF. Quyết định 663/QĐ-UBCK thay thế Quyết định 820 từ **02/11/2026**, đưa ra quy chế tạm thời cho Cổng báo cáo, công bố thông tin và SSC Connect. Quyền tải dữ liệu cấu trúc hàng loạt từ cổng hiện hành cần xác minh riêng. Pilot dùng PDF công khai từ IR, thêm Excel/XBRL khi có kênh được cấp quyền và ghép được đúng phiên bản. [Quyết định 663, Điều 2](https://ssc.gov.vn/cs/idcplg?IdcService=GET_FILE&dDocName=APPSSCGOVVN1620175393&dID=184475&filename=Q%C4%90+663_UBCK.pdf#page=3) · [Quy chế IDS cũ, Điều 7](https://ssc.gov.vn/cs/idcplg?IdcService=GET_FILE&allowInterrupt=1&dDocName=APPSSCGOVVN1620160414&dID=167185&filename=Quyet+dinh+820+Quy+Che+CBTT+IDS.pdf#page=6)

| Nguồn | Cách lấy | Giá trị dùng trong sản phẩm |
|---|---|---|
| Cổng công bố của UBCKNN, HOSE, HNX và UPCoM | Bắt đầu ở cổng công khai, lọc theo sàn, mã, loại hồ sơ, năm và quý. Lưu trang thông báo, ngày đăng và **từng** tệp đính kèm. Dùng mã số doanh nghiệp hoặc định danh pháp nhân cùng lịch sử mã giao dịch và sàn. | Phát hiện sự kiện và đối chiếu danh tính. Cổng UBCKNN có bộ lọc phân biệt mẹ, riêng, tổng hợp, hợp nhất. HNX còn có công văn giải trình riêng. [Cổng công bố UBCKNN](https://congbothongtin.ssc.gov.vn/) · [Công bố UPCoM](https://www.upcom.hnx.vn/vi-vn/thong-tin-cong-bo-up-hnx.html) · [Ví dụ hồ sơ HNX](https://owa.hnx.vn/ftp/cims/2025/3_W6/000000014718137_VI_GiaiTrinhLienQuanDenBCTC_2024.pdf) |
| Trang quan hệ nhà đầu tư (IR) | Mỗi doanh nghiệp có một cấu hình gồm URL mục báo cáo, tên pháp nhân, các miền lưu tệp được xác nhận và cách lấy thông báo. Với giao diện tải động, lấy liên kết công bố qua giao diện, lưu cả trang mẹ. Khi bị chặn hoặc đường dẫn hỏng, chuyển sang thông báo chính thức khác hoặc nhập thủ công. | PDF gốc, BCTN, báo cáo ESG, văn bản giải trình và báo cáo kiểm toán/soát xét. Gắn nguồn, phạm vi đảm bảo riêng cho từng phần. Đây cũng là đường lấy dữ liệu nhân sự. [BCTN FPT](https://fpt.com/vi/nha-dau-tu/bao-cao-thuong-nien) · [Quy định công bố và mẫu BCTN, Phụ lục IV](https://congbaocdn.chinhphu.vn/180507251028987904/2026/5/29/469540-1779783184_v1_1780016936_signed.pdf) |
| PDF do người dùng tải lên | Ghi `source_type=user_upload`, hash, đơn vị sở hữu, phạm vi chia sẻ và mốc người dùng cung cấp. Cho xác nhận đơn vị báo cáo, kỳ và loại bảng khi bìa mờ. | Cho phép kiểm chứng “đúng theo tệp đã nộp”. Muốn hiện “đã công bố tại ngày X” cần thêm bằng chứng công bố. Tệp riêng dùng lưu trữ và chỉ mục theo khách hàng, có cơ chế xóa. |
| Dữ liệu cấu trúc | Tra cứu metadata mã, ngành và dùng số liệu đã cấp quyền để tìm bất đồng. Lưu nhà cung cấp, phiên bản, đơn vị và định nghĩa chỉ tiêu cho từng phép đối chiếu. | Sai khác mở một phiếu soát xét. Bản cộng đồng Vnstock có phạm vi sử dụng riêng. Với pilot B2B, kiểm tra hợp đồng về lưu cache, hiển thị, xuất Excel và phân phối lại dữ liệu. FiinGroup công bố dịch vụ API dữ liệu doanh nghiệp. [Giấy phép Vnstock](https://vnstocks.com/policies/license) · [FiinGroup Corporate API](https://datafeed.fiingroup.vn/api-datafeed-en/api-corporate) |

**Cách thu thập cho pilot.** Khởi đầu bằng manifest và thao tác tải tay có kiểm tra hash. Sau đó tự động hóa những nguồn cho phép dùng theo cách đó. Đề xuất một lượt đồng thời/miền, timeout, giới hạn kích thước và loại tệp, lùi thời gian khi gặp 429, hỗ trợ HTTP 304 nếu có. Ghi cả lỗi và ngày cần thử lại. Tệp tải dở chưa được kích hoạt. Khi cùng URL đổi nội dung, tạo phiên bản mới. Khi nhiều URL trỏ cùng byte, giữ một bản nội dung và tất cả biên nhận nguồn. Đối với ZIP hoặc thông báo song ngữ, giữ quan hệ gói–tệp và ngôn ngữ. Khi gặp WAF, chuyển nguồn hoặc dùng luồng nhập tay. Thiết kế này dùng được cả khi cổng chưa cung cấp API công khai phù hợp. Tệp dữ liệu có cấu trúc, nếu xuất hiện và có quyền dùng, cũng đi qua cùng bước kiểm chứng.

**Quyền và thời gian.** Theo dõi riêng quyền tải, xử lý nội bộ, hiển thị trích đoạn và phát lại nguyên tệp. Demo công khai có thể phát lại kết quả, dẫn về bản PDF của doanh nghiệp và dùng tài liệu tự tạo khi cần một gói tải về. Với tệp nội bộ, mặc định OCR tại chỗ. Nếu khách hàng chọn xử lý đám mây, ghi rõ tài liệu/vùng được gửi, nhà xử lý, vùng lưu, thời hạn và quyền xóa theo chính sách đã thống nhất. Đối với HR, pilot dùng số liệu tổng hợp đã công bố. [Luật Bảo vệ dữ liệu cá nhân](https://vanban.chinhphu.vn/?docid=214590&pageid=27160&typegroupid=3) · [Nghị định 356/2025/NĐ-CP](https://vanban.chinhphu.vn/?docid=216387&pageid=27160)

### Bốn bản ghi cần lưu

| Bản ghi | Trường tối thiểu |
|---|---|
| Sự kiện công bố | ID pháp nhân, sàn tại thời điểm công bố, URL thông báo, tên tệp, loại báo cáo, riêng/mẹ/tổng hợp/hợp nhất, ngày đầu–cuối kỳ, ngày ký, ngày/giờ công bố và độ chính xác, múi giờ `Asia/Ho_Chi_Minh`, lần đầu quan sát, nguồn của từng mốc. |
| Phiên bản tài liệu | ID sự kiện, URL PDF, SHA-256, số byte/trang, ngôn ngữ, trạng thái đảm bảo, chế độ kế toán được công bố, phiên bản trước, kiểu quan hệ và căn cứ ghép. Lưu hash bản tải, bản render, phiên bản parser và cấu hình OCR riêng. |
| Ô số hoặc đoạn dẫn | ID tệp, `page_index0`, số trang in, kích thước và hướng trang, vùng tọa độ trong PDF gốc, hàng/cột hoặc đoạn dẫn, tiêu đề cột, mã dòng, nhãn, chuỗi gốc, giá trị Decimal, hệ số đơn vị, loại kỳ, phạm vi, phương pháp đọc và các kết quả kiểm tra. |
| Câu hỏi và kết quả | Kế hoạch truy vấn, ngày chốt, phiên bản đã dùng, tất cả nguồn và toán hạng, trạng thái, phần thiếu, lượt OCR/LLM, độ trễ và chi phí. Ghi đủ để tái chạy với cache đóng băng. |

Chọn phiên bản qua `published_at ≤ knowledge_as_of`. Nếu chỉ biết ngày, dùng truy vấn cuối ngày địa phương hoặc ghi thời điểm trong ngày chưa xác định. Ngày kết thúc kỳ, ngày ký, ngày đăng và ngày máy tải phục vụ bốn mục đích khác nhau. Nếu chỉ có ngày của thông báo cũ và hash quan sát hôm nay, ghi rõ mức chứng cứ về thời điểm của **chính phiên bản byte**. Tệp có lịch sử chưa đủ vẫn hữu ích cho tra cứu hiện tại. Ví dụ, hai thông báo SSI có ngày đầy đủ và các tệp mẫu có hash quan sát ngày 01/12/2026.

## 3. Tích hợp vào FiSco và xử lý tài liệu Việt Nam

`MarketProvider` đã có hợp đồng phân giải pháp nhân, liệt kê hồ sơ theo ngày, lấy số liệu và mở bằng chứng. `StaticFixtureProvider` đã có test số VND và bản điều chỉnh đi qua grid, biểu đồ, kịch bản và Excel. Dịch vụ chạy thật đang đăng ký riêng `SecEdgarProvider`. Tên thị trường `vn` hiện chuẩn hóa thành `VN_HOSE`. Đề xuất điều phối theo thị trường trước bước lập kế hoạch SEC, thêm một provider Việt Nam dùng chung nhiều sàn và lưu sàn riêng với quốc gia. Tài liệu SME chưa niêm yết cần nguồn riêng và sàn để trống. [Hợp đồng provider](../src/runtime/market_provider.py#L349) · [Registry khi chạy thật](../src/runtime/live_sec.py#L235) · [Test VND giả lập](../tests/test_commercial_roadmap_and_portability.py#L485)

`SourceLocator` đã có trang, bảng, hàng, cột, nhãn, đoạn trích và hash. Adapter Docling giữ chỉ số hàng/cột, chuyển số trang về gốc 0, chủ động bỏ bảng có provenance trên nhiều trang và đang đặt `do_ocr=False`. Cần bổ sung tọa độ ô, phép biến đổi khi xoay, bộ ghép bảng xuyên trang và OCR tiếng Việt. Cache hiện nhận client SEC. Tái sử dụng cách ghi tệp nguyên tử và kiểm tra hash qua một bộ tải VN độc lập. Cây phép tính `Decimal` và cơ chế xuất công thức Excel là các điểm tái sử dụng có thể kiểm thử trực tiếp. [SourceLocator](../src/runtime/market_provider.py#L120) · [Adapter Docling](../src/ingestion/docling_pdf.py#L10) · [Cache nguồn](../src/ingestion/sec_corpus.py#L52) · [Cây phép tính](../src/runtime/calc_tree.py#L56)

```mermaid
flowchart LR
    A["Thông báo chính thức hoặc PDF tải lên"] --> B["Lưu phiên bản, hash và ngày công bố"]
    B --> C{"Chất lượng từng vùng trang"}
    C -->|"Văn bản và bảng đọc được"| D["Đọc văn bản, ô và tọa độ"]
    C -->|"Ảnh hoặc bảng hỗn hợp"| E["OCR tại chỗ và đọc lại vùng nghi vấn"]
    D --> F["Chuẩn hóa kỳ, đơn vị, ngành và phạm vi"]
    E --> F
    F --> G["Kiểm tra đẳng thức và gắn nguồn cho từng dữ kiện"]
    G --> H["Tra số, tìm thuyết minh hoặc so hai phiên bản"]
    H --> I["Kiểm chứng toàn bộ yêu cầu rồi trả lời, mở PDF và xuất Excel"]
```

1. **Phân loại theo vùng.** Đo mật độ chữ có nghĩa, tỷ lệ ký tự hỏng, diện tích ảnh, góc xoay và vị trí bảng. Có lớp chữ nhưng chữ nền sai vẫn có thể cần OCR. Giữ nguyên bytes, CropBox và hướng gốc. Với TCVN3/VNI, chỉ chuyển mã khi nhận diện được và đối chiếu mẫu. Lưu song song chuỗi gốc và bản Unicode NFC. Dùng chữ bỏ dấu để tìm biến thể tên, giữ nguyên dấu khi trích dẫn.
2. **Đọc số theo ngữ cảnh.** Bản có chữ dùng parser sẵn có, thêm Docling khi cần cấu trúc bảng. Bản scan thử OCR tiếng Việt tại chỗ với một baseline đơn giản và PaddleOCR-VL làm ứng viên. Với dấu đỏ hoặc đường kẻ che chữ, thử bản ảnh đã xử lý song song ảnh gốc. Giữ tiêu đề nhiều tầng, cột kỳ này/kỳ trước, số đầu năm, số so sánh đã trình bày lại và đơn vị của từng bảng. Bảng kéo qua trang chỉ ghép khi khớp tiêu đề, đơn vị và cột. Luôn lưu ánh xạ vùng cắt về trang ban đầu. [Tùy chọn bảng của Docling](https://docling-project.github.io/docling/usage/advanced_options/) · [PaddleOCR-VL](https://www.paddleocr.ai/main/en/version3.x/algorithm/PaddleOCR-VL/PaddleOCR-VL.html)
3. **Chuẩn hóa có thể đảo ngược.** Với bảng tiếng Việt ghi “triệu đồng”, `(1.234,50)` trở thành `Decimal("-1234.50") × 10⁶ VND`. Tách tiền, người, phần trăm và điểm phần trăm. Xác định quy ước theo bảng và ngôn ngữ. Với chuỗi mơ hồ như `1.234`, giữ cả cách đọc khả dĩ đến khi xác định được. Ô trống, gạch ngang, số 0 và số âm có trạng thái riêng. Gắn mã dòng với **biểu mẫu + phiên bản + nhãn + phạm vi + kỳ**. Mã 20 trên KQKD và mã 20 trên lưu chuyển tiền tệ có nghĩa khác nhau.
4. **Đọc lại có giới hạn.** Khi hai cách đọc bất đồng, đẳng thức lệch hoặc tiêu đề cột chưa rõ, lấy vùng số cùng nhãn, đầu cột và đơn vị. Chạy tối đa một lượt đọc lại theo ngân sách, lưu từng giả thuyết và ảnh nguồn. VLM đám mây là một nhánh thử nghiệm có thể tắt. Nếu còn hai cách đọc hợp lý, chuyển review hoặc trả lý do thiếu dữ liệu. Với PyMuPDF, cân nhắc điều kiện AGPL/thương mại trước khi chọn cho bản phân phối. [Điều kiện PyMuPDF](https://pymupdf.readthedocs.io/en/latest/about.html)
5. **Hỏi đáp trên dữ kiện đã ràng buộc.** Số đơn lẻ đi qua kho fact. Thuyết minh, ý kiến kiểm toán và chính sách lao động đi qua tìm kiếm tiếng Việt theo đoạn/trang. Dùng tìm từ khóa có dấu, mã chỉ tiêu và tên viết tắt làm baseline. Thử embedding đa ngữ và reranker trên cùng câu hỏi, cùng phạm vi hồ sơ và ngân sách ngữ cảnh. Mỗi kết luận giữ đoạn hỗ trợ. Ví dụ, chỉ nêu dư nợ nhóm 3–5 hoặc tồn kho theo dự án khi thuyết minh có bảng đúng phạm vi. [Ứng viên embedding đa ngữ BGE-M3](https://huggingface.co/BAAI/bge-m3)

