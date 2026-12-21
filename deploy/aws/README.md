# FiSco trên AWS

[Mở sơ đồ bằng Draw.io](../../docs/assets/fisco-aws.drawio) · [Xem ảnh sơ đồ](../../docs/assets/fisco-aws.png) · [Cách chuẩn bị dữ liệu](../../docs/OPERATOR_RUNBOOK.md#run-the-docker-workspace)

![Kiến trúc FiSco trên AWS — CloudFront HTTPS, WAF, ALB, Private EC2 và Private RDS](../../docs/assets/fisco-aws.png)

Cấu hình này triển khai FiSco trên AWS với đường dẫn web **`https://<id>.cloudfront.net`** trực tiếp trên trình duyệt (không cần mua tên miền riêng), đồng thời giữ toàn bộ máy chủ ứng dụng và cơ sở dữ liệu nằm trong **Private Subnet**:

| Tầng / Thành phần | Cấu hình |
|---|---|
| **Edge & HTTPS** | **AWS WAF** (giới hạn tần suất 300 req/5 phút/IP + `AWSManagedRulesKnownBadInputsRuleSet`) → **Amazon CloudFront** cấp chứng chỉ TLS HTTPS miễn phí (`https://<id>.cloudfront.net`), tắt cache cho API streaming và bật `SecurityHeadersPolicy` |
| **Load Balancer** | **Application Load Balancer** đặt trên 2 Public Subnets (`us-east-1a`, `us-east-1b`), Security Group chỉ nhận traffic từ AWS Managed Prefix List của CloudFront (`com.amazonaws.global.cloudfront.origin-facing`) và kiểm tra header bí mật `X-Origin-Verify` |
| **Region & VPC** | `us-east-1`, VPC `10.42.0.0/20` (Public subnets `10.42.0.0/24`, `10.42.1.0/24`; Private app `10.42.2.0/24`; Private data `10.42.4.0/24`, `10.42.5.0/24`) |
| **Public subnets (`1a`, `1b`)** | Đặt **ALB** và **NAT Gateway** + Elastic IP cho lưu lượng outbound |
| **Private app subnet (`1a`)** | **EC2 `m7i-flex.large`** (Free-Tier eligible, non-burstable, Ubuntu 24.04, 2 vCPU, 8 GiB RAM, **không có Public IPv4**, IMDSv2 `hop=1`) chạy Docker container FiSco ([compose.aws.yml](compose.aws.yml)), App SG chỉ nhận TCP `18765` từ ALB SG |
| **Private data subnets (`1a`, `1b`)** | **Amazon RDS PostgreSQL 17.12 + pgvector** (`db.t4g.micro`, 20 GiB `gp3` mã hóa KMS, `publicly_accessible = false`, route table cô lập không có đường ra internet, RDS SG chỉ nhận TCP `5432` từ App SG) |
| **Lưu trữ & Artifacts** | **EBS 30 GiB `gp3`** mã hóa (OS, 3 GiB swap, cache local PDFs/Nomic) · **Amazon S3** riêng tư (SSE-S3 AES-256, Block Public Access, bucket policy bắt buộc HTTPS) kéo qua **S3 Gateway VPC Endpoint** miễn phí |
| **Bí mật & Quản trị** | Mật khẩu RDS và cấu hình tùy chọn (`GROQ_API_KEY`, `SEC_USER_AGENT`, cờ bật Groq/Live SEC) do **AWS Secrets Manager** (mã hóa KMS) quản lý, EC2 đọc lúc boot qua TLS (không lưu trong Git, `user_data` hay Terraform state) · **SSM Session Manager** cho shell quản trị không cần SSH · **CloudWatch** thu thập log PostgreSQL (lưu 7 ngày) và metrics |

Mặc định chạy offline với hồ sơ Cisco & P&G FY2026 (không cài OCR). Để bật **Groq** (LLM answer/translator + NLU + Copilot) và **Live SEC EDGAR** trực tiếp khi quay demo, nạp khóa vào secret `runtime_secret_arn` trên AWS Secrets Manager (xem bước 3).

> **Lưu ý truy cập:** Đường dẫn `https://<id>.cloudfront.net` mở thẳng vào giao diện FiSco single-user (không có màn hình đăng nhập) để tiện demo và chia sẻ. Mọi kết nối ngoài CloudFront đều bị chặn bởi ALB Security Group và `X-Origin-Verify`, cùng WAF giới hạn tốc độ theo IP. Hãy chạy `terraform destroy` ngay sau khi demo/quay xong.

## 1. Chuẩn bị trên Windows

Chạy PowerShell từ thư mục gốc của repo với Git, Python 3.12, Terraform 1.10 trở lên và AWS CLI v2 (tùy chọn cài thêm [Session Manager plugin](https://docs.aws.amazon.com/systems-manager/latest/userguide/install-plugin-windows.html) nếu muốn mở shell debug EC2).

> **Quan trọng:** Không chạy `terraform apply` bằng tài khoản AWS `root`. Dùng IAM role có quyền triển khai VPC, EC2, RDS, ELBv2, CloudFront, WAFv2, S3, IAM, Secrets Manager, KMS, CloudWatch Logs, SSM Parameter Store và `iam:PassRole` cho EC2.

```powershell
$env:AWS_PROFILE = 'default'
$expectedAccountId = '<12-digit-aws-account-id>'
$callerAccountId = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -or $expectedAccountId -notmatch '^[0-9]{12}$' -or $callerAccountId -ne $expectedAccountId) {
  throw 'Kiểm tra lại tài khoản AWS dự kiến và phiên đăng nhập hiện tại'
}
$env:TF_VAR_account_id = $expectedAccountId
$tf = if (Test-Path .local/aws-tools/terraform.exe) { (Resolve-Path .local/aws-tools/terraform.exe).Path } else { 'terraform' }
```

Terraform bắt buộc khai báo rõ `account_id` gồm 12 chữ số (không có giá trị mặc định) và khóa `allowed_account_ids` tại provider để tránh triển khai nhầm tài khoản. Không đưa thông tin đăng nhập vào mã. Giữ state tại `deploy/aws/terraform.tfstate` trên máy này cho tới khi dọn xong.

## 2. Đóng gói và xem plan

Cần có `.local/filingscope/active.json`, generation hiện hành và hai snapshot Nomic trong cache Hugging Face. Nếu cache nằm ở vị trí khác, đặt `$env:FISCO_HF_HUB` trỏ tới thư mục `hub`.

```powershell
.venv/Scripts/python.exe -m deploy.aws.package
if ($LASTEXITCODE) { throw 'Không đóng gói được FiSco' }
& $tf -chdir=deploy/aws init
if ($LASTEXITCODE) { throw 'Terraform init thất bại' }
& $tf -chdir=deploy/aws plan "-out=workspace.tfplan"
```

Kiểm tra plan thành công trước khi tiếp tục. Lần đầu có **44 tài nguyên mới** (VPC 3 tầng 2 AZ, NAT Gateway, S3 Gateway Endpoint, ALB + Listener/Rule `X-Origin-Verify`, AWS WAFv2, CloudFront HTTPS, RDS PostgreSQL 17.12 trong private data subnets, CloudWatch Log Group, S3 + TLS policy, Secrets Manager runtime config, IAM role tối thiểu và EC2 `m7i-flex.large` trong private app subnet). Tệp `.local/aws/workspace.tar` chỉ gồm mã nguồn, [compose.aws.yml](compose.aws.yml), dữ liệu SEC đã kiểm tra và mô hình Nomic — không kèm `.env` hay dữ liệu QA/labels. Không thay tệp sau khi tạo plan.

## 3. Khởi tạo và truy cập web HTTPS

Bước này bắt đầu tính phí, tải gói lên S3 riêng tư, khởi tạo RDS + CloudFront + ALB (khoảng 7–12 phút), sau đó EC2 tự build container và nạp chỉ mục pgvector. Chỉ chạy sau khi kiểm tra đúng plan vừa tạo.

```powershell
& $tf -chdir=deploy/aws apply workspace.tfplan
if ($LASTEXITCODE) { throw 'Kiểm tra kết quả apply' }
$webUrl = & $tf -chdir=deploy/aws output -raw web_url
Write-Host "FiSco Web URL: $webUrl"
```

Sau khi EC2 hoàn tất cloud-init và target group trên ALB chuyển sang trạng thái `healthy` (`/healthz` trả `200`), mở trực tiếp `$webUrl` (`https://<id>.cloudfront.net`) trên trình duyệt (có thể kiểm tra `$webUrl/api/workspace`). Thử *What were The Procter & Gamble Company's total assets in FY2026?* và kiểm tra trạng thái `VERIFIED`.

### Bật Groq và Live SEC (tùy chọn cho demo)

Để bật đồng thời **Groq** (answer generator, dịch EN/VI, LLM NLU và Copilot) và **Live SEC EDGAR** mà không lưu khóa trong Git hay `terraform.tfstate`, nạp JSON cấu hình vào secret `runtime_secret_arn` trên Secrets Manager (có thể tạo secret trước bằng `-target=aws_secretsmanager_secret.runtime_config`, nạp giá trị rồi mới `apply` toàn bộ, hoặc cập nhật secret và thay mới EC2):

```powershell
$secretArn = & $tf -chdir=deploy/aws output -raw runtime_secret_arn
$payload = @{
  GROQ_API_KEY        = $env:GROQ_API_KEY
  SEC_USER_AGENT      = $env:SEC_USER_AGENT   # dạng "FiSco research email@example.com"
  FISCO_LIVE_SEC      = '1'
  FISCO_LLM_NLU       = '1'
  FISCO_ASSISTANT_LLM = '1'
  FISCO_NLU_MAX_CALLS = '20'
} | ConvertTo-Json -Compress
aws secretsmanager put-secret-value --region us-east-1 --secret-id $secretArn --secret-string $payload
```

Nếu cần xem tiến độ bootstrap hoặc debug trên EC2 mà không mở SSH, dùng SSM Session Manager:

```powershell
$id = & $tf -chdir=deploy/aws output -raw instance_id
aws ssm start-session --region us-east-1 --target $id
```

Các lệnh kiểm tra trên EC2:

```sh
sudo cloud-init status --long
sudo tail -n 50 /var/log/cloud-init-output.log
sudo docker compose --project-directory /opt/fisco -f /opt/fisco/deploy/aws/compose.aws.yml ps
sudo docker compose --project-directory /opt/fisco -f /opt/fisco/deploy/aws/compose.aws.yml logs --tail 40 workspace
systemctl list-timers fisco-stop.timer
```

## 4. Chi phí ước tính và dọn tài nguyên sau khi quay

EC2 được hẹn tự dừng sau **3 giờ kể từ mỗi lần khởi động**, kể cả thời gian build.

> **Lưu ý chi phí:** Timer 3 giờ chỉ dừng EC2; **NAT Gateway**, **ALB**, **RDS** và **WAF** vẫn tiếp tục tính phí theo giờ cho tới khi bạn chạy `terraform destroy`. Hãy chạy `destroy` ngay sau khi quay xong.

Ước tính khoảng **0,60 USD cho 3 giờ** tại `us-east-1` nếu dọn ngay (chưa tính S3, lưu lượng NAT ngoài S3, thuế hay Free Tier / AWS Credits — với tài khoản Free Plan, `m7i-flex.large` và RDS được trừ vào AWS Credits):

- **EC2 `m7i-flex.large` Linux On-Demand** (2 vCPU, 8 GiB RAM, Free-Tier eligible): ~0,287 USD (~0,0958 USD/giờ × 3h).
- **NAT Gateway + EIP** (không tính phí kéo `workspace.tar` vì đi qua S3 Gateway Endpoint miễn phí): ~0,150 USD (0,050 USD/giờ × 3h).
- **Application Load Balancer**: ~0,070 USD (~0,0225 USD/giờ × 3h + LCU tối thiểu).
- **RDS `db.t4g.micro` PostgreSQL 17** Single-AZ + 20 GiB `gp3`: ~0,058 USD.
- **AWS WAFv2** (Web ACL + 2 rule) + **CloudFront** (Free Tier 1 TB/tháng): ~0,025 USD.
- **EBS 30 GiB `gp3`** + **Secrets Manager** (1 secret do RDS quản lý): ~0,012 USD.

Chạy lệnh sau từ phiên PowerShell đã thiết lập ở bước 1 và kiểm tra danh sách trước khi xác nhận:

```powershell
& $tf -chdir=deploy/aws destroy
```

`destroy` xóa toàn bộ 44 tài nguyên gồm CloudFront, WAF, ALB, EC2, ổ đĩa EBS, RDS PostgreSQL 17, cả 2 secret trong Secrets Manager, NAT Gateway, VPC, CloudWatch Log Group và bucket/object S3. Sao lưu trước nếu cần giữ dữ liệu. Thay đổi gói, bootstrap hoặc AMI cũng có thể khiến Terraform thay mới EC2. Không dùng lại file `.tfplan` cũ sau khi hạ tầng thay đổi.
