# Intent-Based Network Automation using AI

Tự động hóa mạng doanh nghiệp dựa trên intent cho LAN, VLAN và SD-WAN, sử dụng trí tuệ nhân tạo.
Intent-based enterprise network automation for LAN, VLAN and SD-WAN, using AI.

**[Tiếng Việt](#tiếng-việt)** · **[English](#english)**

---

# Tiếng Việt

## Giới thiệu

Khi cấu hình mạng bằng tay, một yêu cầu đơn giản như tách một phòng ban ra mạng riêng cũng cần nhiều câu lệnh trên nhiều
thiết bị. Cách làm này chậm, dễ sai, và sau đó khó biết mạng còn chạy đúng yêu cầu hay không.

Đồ án này xây dựng một hệ thống mạng dựa trên intent (Intent-Based Networking, IBN). Người quản trị chỉ cần nêu kết quả
mong muốn bằng một câu tiếng Việt, ví dụ:

```text
Tạo LAN DuAnMoi 10.6.150.0/24 cho h33, h36, h41
```

Hệ thống tự hiểu câu, kiểm tra, sinh lệnh, triển khai lên mạng, rồi đo trên mạng đang chạy để biết yêu cầu đã đạt chưa.
Mạng dùng trong đồ án là mạng mô phỏng mạng doanh nghiệp, chạy bằng Mininet và Open vSwitch.

## Tính năng chính

| Nhóm | Hệ thống làm được gì |
|---|---|
| Hiểu câu intent | Mô hình ngôn ngữ (LLM) đọc câu, bộ quy tắc và mô hình học máy đối chiếu lại. Câu thiếu thông tin hoặc còn mơ hồ thì hệ thống hỏi lại |
| Câu nêu mục tiêu | Câu như "Tôi muốn phòng Kế toán an toàn hơn" được đổi thành vài phương án cụ thể để người dùng chọn |
| Kiểm tra và phê duyệt | Kiểm tra tính hợp lệ, xung đột và khả thi, cho xem trước lệnh, chấm điểm rủi ro, chờ người có quyền duyệt |
| Triển khai | Chỉ áp dụng phần thay đổi, kiểm chứng bằng gói tin thật, không đạt thì tự quay về phiên bản trước |
| Giám sát và tự khắc phục | Đối chiếu định kỳ cấu hình thật với intent, tự sửa khi bị lệch, cảnh báo khi vượt phạm vi tự xử lý |
| SD-WAN | Đo độ trễ, jitter và mất gói của từng đường WAN, tự chuyển đường khi không đạt SLA, dự đoán đường sắp kém |
| Quản trị mạng | Sơ đồ mạng trực tiếp, điểm sức khỏe, cảnh báo và sự cố, băng thông, luồng lưu lượng, nhật ký, sao lưu cấu hình, địa chỉ IP, tiếp nhận thiết bị mới |
| Người dùng | Bốn vai trò, phân quyền theo chi nhánh, nhật ký kiểm toán, phiên bản cấu hình và quay lui |

### Các loại intent

| Loại | Câu ví dụ | Kết quả trên mạng |
|---|---|---|
| VLAN | `Tạo VLAN 160 tên DuAnA cho h31, h34, h40` | Các máy vào chung một VLAN, giữ địa chỉ cũ |
| LAN | `Tạo LAN DuAnMoi 10.6.150.0/24 cho h33, h36, h41` | Các máy nhận dải địa chỉ mới, có gateway riêng |
| Định tuyến | `Định tuyến giữa LAN DuAn và LAN ThietBi` | Hai LAN liên lạc được với nhau |
| ACL | `Chặn LAN DuAn truy cập web của LAN ThietBi` | Chặn một dịch vụ giữa hai LAN hoặc VLAN |
| Chặn hai máy | `Chặn h31 truy cập h32` | Hai máy không liên lạc được với nhau |
| Cho phép | `Chỉ cho phép IT truy cập Camera` | Mở hoặc siết quyền giữa hai phòng ban |
| QoS | `Giới hạn băng thông h31 10 Mbps` | Đặt mức trần, mức bảo đảm hoặc độ ưu tiên |
| SD-WAN | `Thoại tại CN3 đi MPLS, dự phòng Internet` | Ứng dụng đi đúng đường WAN đã chọn |

## Kiến trúc

```mermaid
flowchart LR
    A[Câu intent] --> B[Hiểu câu]
    B --> C[Kiểm tra]
    C --> D[Phê duyệt]
    D --> E[Lập kế hoạch và triển khai]
    E --> F[(Mạng đang chạy)]
    F --> G[Giám sát và kiểm chứng]
    G -- lệch so với intent --> E
    G -- đạt --> H[Lưu kết quả]
```

Hệ thống gồm bốn phần:

| Phần | Vai trò |
|---|---|
| `frontend` | Website quản trị, chạy trên trình duyệt |
| `backend` | API và lõi IBN: hiểu câu, kiểm tra, lập kế hoạch, giám sát. Chạy bằng tài khoản thường |
| `netlab-agent` (`backend/runner.py`) | Dựng mạng và chạy lệnh trên thiết bị. Chạy bằng quyền root, chỉ nhận lệnh qua một Unix socket |
| ONOS | Bộ điều khiển SDN, quản lý các switch của trụ sở và chi nhánh CN5 qua OpenFlow |

### Mạng mô phỏng

File `backend/topos/enterprise6.py` khai báo một doanh nghiệp có sáu địa điểm, nối với nhau qua MPLS, Internet và LTE.

| Mã | Địa điểm | Mô hình mạng | Nút định tuyến | Switch | Máy |
|---|---|---|---|---|---|
| HQ | Trụ sở Hà Nội | Hai lớp, hai lõi, ONOS điều khiển | 4 | 11 | 34 |
| CN1 | Chi nhánh Hải Phòng | Mạng phẳng | 1 | 1 | 6 |
| CN2 | Chi nhánh Đà Nẵng | Hai lớp, gộp dây LACP | 1 | 4 | 6 |
| CN3 | Chi nhánh TP. Hồ Chí Minh | Ba lớp, RSTP | 1 | 6 | 9 |
| CN4 | Trung tâm dữ liệu dự phòng Hòa Lạc | VXLAN trên cấu trúc spine-leaf | 7 | 4 | 8 |
| CN5 | Chi nhánh Quy Nhơn | SDN, ONOS điều khiển | 1 | 3 | 4 |

### Công nghệ

| Phần | Công nghệ |
|---|---|
| Backend | Python, FastAPI, SQLite |
| Trí tuệ nhân tạo | LLM chạy cục bộ (Ollama, LM Studio) hoặc qua API; scikit-learn; CRF |
| Mạng | Mininet, Open vSwitch, ONOS 2.7, BIRD 2 (BGP, OSPF, BFD), keepalived, conntrackd, IPsec, iptables, HTB |
| Giao diện | React, Vite, React Flow |

## Cấu trúc thư mục

```text
backend/
  app/            lớp HTTP: đăng nhập, phân quyền, các nhóm API
  ibn/            lõi IBN
    fulfillment/    hiểu câu, dịch và kiểm tra, lập kế hoạch, triển khai
    assurance/      giám sát, kiểm chứng, tự khắc phục, sức khỏe mạng, SD-WAN
    nms/            cảnh báo, thông báo, sao lưu cấu hình, địa chỉ IP, tiếp nhận thiết bị
    adapters/       lệnh cho Open vSwitch, router, tường lửa, ONOS, Mininet
    ssot/           cơ sở dữ liệu: phiên bản intent, trạng thái mạng, nhật ký
    ai/             phần dùng chung của các mô hình học máy
  topos/          khai báo mạng mô phỏng
  baselines/      công cụ đo và so sánh
  deploy/         file dịch vụ systemd
  runner.py       netlab-agent
frontend/src/
  pages/          mỗi trang một thư mục, trùng với đường dẫn trên web
  components/     thành phần dùng chung
  api/ data/      gọi backend, dữ liệu dùng chung giữa các trang
thuc_nghiem/      100 câu của bốn kịch bản, chương trình đo và kết quả
```

## Cài đặt và chạy

### Yêu cầu

| Thành phần | Phiên bản |
|---|---|
| Máy ảo Linux | Ubuntu có systemd, kernel 4.17 trở lên, quyền `sudo` |
| Python | 3.10 trở lên |
| Node.js | 20.19 trở lên, cài trên máy chạy giao diện |
| Docker | Dùng để chạy ONOS |

### 1. Lấy mã nguồn và cài gói (trong máy ảo)

```bash
git clone https://github.com/NguyenKhoa12/intent-based-network-automation-using-AI.git
cd intent-based-network-automation-using-AI/backend

sudo apt update
sudo apt install -y mininet openvswitch-switch python3-pip iperf openssl \
    dnsmasq-base keepalived bird2 conntrackd hostapd wpasupplicant openssh-server snmpd snmp docker.io
pip3 install -r requirements.txt
```

Bản `pip` mới báo `externally-managed-environment` thì thêm `--break-system-packages`. Thiếu một gói mạng như `bird2` hay
`keepalived` thì mạng vẫn dựng được, chỉ phần dùng gói đó không chạy.

### 2. ONOS

```bash
sudo docker run -d --restart unless-stopped --name onos -p 6653:6653 -p 8181:8181 -p 8101:8101 \
    -e ONOS_APPS=drivers,openflow,gui2 onosproject/onos:2.7.0
```

Ghi tài khoản REST của ONOS vào `/etc/netlab/onos.env`, chỉ root đọc được:

```text
ONOS_USER=<tài khoản>
ONOS_PASSWORD=<mật khẩu>
```

### 3. Dịch vụ netlab-agent

Sửa `deploy/netlab-agent.service` và `deploy/netlab-cli` cho đúng đường dẫn thư mục `backend`; sửa `--owner` thành tài khoản
Linux sẽ chạy backend. Không dùng thư mục chia sẻ của VMware thì bỏ dòng `RequiresMountsFor`.

```bash
sudo cp deploy/netlab-agent.service /etc/systemd/system/
sudo install -m 755 deploy/netlab-cli /usr/local/bin/
sudo systemctl daemon-reload
sudo systemctl enable --now netlab-agent
journalctl -u netlab-agent -f
```

Dịch vụ này tự dựng mạng mỗi khi máy ảo khởi động. Lệnh `sudo netlab-cli` mở dấu nhắc `mininet>` vào mạng đang chạy.

### 4. Backend

Đặt khóa ký token và mật khẩu quản trị trước lần chạy đầu tiên. Nếu bỏ qua, hệ thống dùng mật khẩu mặc định khai trong
`app/config.py`, chỉ phù hợp với phòng lab.

```bash
export JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export ADMIN_PASSWORD='<mật khẩu mạnh>'
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Muốn backend tự chạy cùng máy ảo thì cài `deploy/netlab-backend.service` theo cách tương tự bước 3. Biến môi trường của dịch
vụ đặt trong file `~/.netadmin/backend.env`.

### 5. Giao diện

Sửa `VM_URL` trong `frontend/vite.config.js` thành `http://<IP máy ảo>:8000`, rồi chạy từ thư mục gốc của repo:

```bash
cd frontend
npm install
npm run dev
```

Mở `http://localhost:5173` và đăng nhập bằng tài khoản quản trị.

### 6. Mô hình ngôn ngữ

```bash
ollama pull qwen2.5:3b
```

Vào Hệ thống › Mô hình ngôn ngữ (LLM), nhập `http://<IP máy chạy Ollama>:11434/v1`, chọn model rồi bấm Thử. Nếu Ollama chạy ở
máy khác thì đặt `OLLAMA_HOST=0.0.0.0` trên máy đó. Khi không gọi được LLM, mô hình học máy hiểu câu thay và người dùng phải
xác nhận lại.

## Cấu hình

Mọi biến môi trường đều có giá trị mặc định. Danh sách đầy đủ nằm trong `backend/app/config.py` và `backend/ibn/config.py`.

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `JWT_SECRET` | sinh ngẫu nhiên | Khóa ký token đăng nhập |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | xem `app/config.py` | Tài khoản quản trị đầu tiên |
| `DB_PATH` | `~/.netadmin/netadmin.db` | File cơ sở dữ liệu, không đặt trong thư mục chia sẻ |
| `APPROVAL_REQUIRED` | `1` | Thay đổi phải được duyệt trước khi triển khai |
| `AUTO_ROLLBACK` | `1` | Tự quay về phiên bản trước khi kiểm chứng không đạt |
| `ASSURANCE_INTERVAL` | `30` | Chu kỳ đối chiếu cấu hình, tính bằng giây |
| `ASSURANCE_AUTO_FIX` | `1` | Tự sửa khi cấu hình bị lệch |
| `SDWAN_INTERVAL` | `5` | Chu kỳ đo đường WAN, tính bằng giây |

## Công cụ đo

Chạy trong thư mục `backend`, khi mạng đang hoạt động (riêng lệnh đầu không cần mạng):

```bash
python3 -m ibn.fulfillment.ingestion.nlu eval --loi
sudo python3 baselines/sdn_automation.py baselines/scenarios/enterprise6_campus5.json --repeat 5 --out ket_qua.csv
sudo python3 baselines/gateway_probe.py --minutes 10
python3 baselines/faults.py run baselines/faults/enterprise6.json
python3 baselines/sw01_eval.py
```

Theo thứ tự, các lệnh trên đo độ chính xác của bộ hiểu câu, đo mô hình đối chứng điều khiển thẳng qua ONOS, đo thời gian
gián đoạn của gateway, chạy kịch bản sự cố có nhãn, và đo khả năng dự đoán đường WAN sắp kém.

Thực nghiệm bốn kịch bản với 100 câu yêu cầu nằm ở [thuc_nghiem](thuc_nghiem/README.md).

## Giới hạn

- Mạng được mô phỏng trong một máy ảo, chưa thử trên thiết bị thật.
- Câu huấn luyện của bộ hiểu câu được sinh từ các mẫu trong `backend/ibn/fulfillment/ingestion/nlu/dataset.py`, không phải bộ dữ liệu chuẩn.
- Website chạy HTTP, chưa có TLS. Chỉ dùng trong phòng lab, không mở cổng ra Internet.

## Xử lý sự cố

| Hiện tượng | Cách xử lý |
|---|---|
| Website báo mạng chưa chạy | Xem `journalctl -u netlab-agent -b`, sửa lỗi rồi `sudo systemctl restart netlab-agent` |
| Mạng không dựng được sau khi máy ảo tắt đột ngột | Chạy `sudo mn -c` rồi khởi động lại `netlab-agent` |
| Vừa cập nhật mã nguồn | `sudo systemctl restart netlab-agent netlab-backend` |
| `database is locked` | Đặt `DB_PATH` trên ổ đĩa của máy ảo |
| Bị đăng xuất mỗi lần khởi động lại backend | Đặt `JWT_SECRET` cố định |
| Website không kết nối được máy chủ | Kiểm tra `VM_URL` và chạy uvicorn với `--host 0.0.0.0` |

---

# English

## Overview

Configuring a network by hand is slow and error-prone. Even a simple request, such as moving a department to its own
network, takes many commands on many devices, and it is hard to tell afterwards whether the network still does what was asked.

This graduation project builds an Intent-Based Networking (IBN) system. The administrator states the desired result in one
Vietnamese sentence, for example:

```text
Tạo LAN DuAnMoi 10.6.150.0/24 cho h33, h36, h41
(Create LAN DuAnMoi 10.6.150.0/24 for h33, h36, h41)
```

The system understands the sentence, checks it, generates the commands, deploys them, and then measures the running network to
confirm the request was met. The network is an emulated enterprise network built with Mininet and Open vSwitch.

## Key features

| Area | What the system does |
|---|---|
| Intent understanding | A large language model (LLM) reads the sentence; a rule-based parser and a machine-learning model cross-check it. The system asks back when a sentence is incomplete or ambiguous |
| Goal-style requests | A sentence such as "I want the Accounting department to be safer" becomes a few concrete options to choose from |
| Validation and approval | Checks validity, conflicts and feasibility, previews the commands, scores the risk and waits for an authorized reviewer |
| Deployment | Applies only what changed, verifies with real packets and rolls back automatically if verification fails |
| Assurance | Regularly compares the real configuration with the intents, repairs drift and raises an alert when repair is out of scope |
| SD-WAN | Measures delay, jitter and loss on each WAN link, switches links when the SLA is violated and predicts degradation |
| Network management | Live topology, health score, alerts and incidents, bandwidth, flows, logs, configuration backup, IP addresses, device onboarding |
| Users | Four roles, per-branch permissions, audit log, configuration versions and rollback |

### Intent types

| Type | Example (Vietnamese) | Effect on the network |
|---|---|---|
| VLAN | `Tạo VLAN 160 tên DuAnA cho h31, h34, h40` | Puts the hosts in one VLAN and keeps their addresses |
| LAN | `Tạo LAN DuAnMoi 10.6.150.0/24 cho h33, h36, h41` | Gives the hosts a new subnet with its own gateway |
| Routing | `Định tuyến giữa LAN DuAn và LAN ThietBi` | Lets two LANs reach each other |
| ACL | `Chặn LAN DuAn truy cập web của LAN ThietBi` | Blocks one service between two LANs or VLANs |
| Block | `Chặn h31 truy cập h32` | Stops two hosts from reaching each other |
| Allow | `Chỉ cho phép IT truy cập Camera` | Opens or restricts access between two departments |
| QoS | `Giới hạn băng thông h31 10 Mbps` | Sets a rate limit, a guaranteed rate or a priority |
| SD-WAN | `Thoại tại CN3 đi MPLS, dự phòng Internet` | Sends an application over the chosen WAN link |

## Architecture

```mermaid
flowchart LR
    A[Intent sentence] --> B[Understand]
    B --> C[Validate]
    C --> D[Approve]
    D --> E[Plan and deploy]
    E --> F[(Running network)]
    F --> G[Monitor and verify]
    G -- drift from intent --> E
    G -- compliant --> H[Record result]
```

| Component | Role |
|---|---|
| `frontend` | Management website running in the browser |
| `backend` | API and IBN core: understanding, validation, planning, monitoring. Runs as a normal user |
| `netlab-agent` (`backend/runner.py`) | Builds the network and runs commands on the devices. Runs as root and accepts commands only through a Unix socket |
| ONOS | SDN controller for the switches of the headquarters and branch CN5, over OpenFlow |

### Emulated network

`backend/topos/enterprise6.py` describes an enterprise with six sites connected over MPLS, Internet and LTE.

| Code | Site | Network model | Routing nodes | Switches | Hosts |
|---|---|---|---|---|---|
| HQ | Hanoi headquarters | Two-tier, dual core, controlled by ONOS | 4 | 11 | 34 |
| CN1 | Hai Phong branch | Flat network | 1 | 1 | 6 |
| CN2 | Da Nang branch | Two-tier with LACP | 1 | 4 | 6 |
| CN3 | Ho Chi Minh City branch | Three-tier with RSTP | 1 | 6 | 9 |
| CN4 | Hoa Lac backup data center | VXLAN over a spine-leaf fabric | 7 | 4 | 8 |
| CN5 | Quy Nhon branch | SDN, controlled by ONOS | 1 | 3 | 4 |

### Technology

| Part | Technology |
|---|---|
| Backend | Python, FastAPI, SQLite |
| AI | LLM running locally (Ollama, LM Studio) or through an API; scikit-learn; CRF |
| Network | Mininet, Open vSwitch, ONOS 2.7, BIRD 2 (BGP, OSPF, BFD), keepalived, conntrackd, IPsec, iptables, HTB |
| Frontend | React, Vite, React Flow |

## Project structure

```text
backend/
  app/            HTTP layer: login, permissions, API groups
  ibn/            IBN core
    fulfillment/    understanding, translation and validation, planning, deployment
    assurance/      monitoring, verification, self-repair, network health, SD-WAN
    nms/            alerts, notifications, configuration backup, IP addresses, onboarding
    adapters/       commands for Open vSwitch, routers, firewalls, ONOS, Mininet
    ssot/           database: intent versions, network state, logs
    ai/             code shared by the machine-learning models
  topos/          emulated network definition
  baselines/      measurement and comparison tools
  deploy/         systemd service files
  runner.py       netlab-agent
frontend/src/
  pages/          one folder per page, matching the URL
  components/     shared components
  api/ data/      backend calls, data shared between pages
thuc_nghiem/      100 requests in four scenarios, the measurement program and the results
```

## Installation

Requirements: an Ubuntu virtual machine with systemd, kernel 4.17 or later and `sudo`; Python 3.10+; Node.js 20.19+ on the
machine that runs the frontend; Docker for ONOS.

**1. Get the code and install the packages (in the virtual machine)**

```bash
git clone https://github.com/NguyenKhoa12/intent-based-network-automation-using-AI.git
cd intent-based-network-automation-using-AI/backend

sudo apt update
sudo apt install -y mininet openvswitch-switch python3-pip iperf openssl \
    dnsmasq-base keepalived bird2 conntrackd hostapd wpasupplicant openssh-server snmpd snmp docker.io
pip3 install -r requirements.txt
```

If a newer `pip` reports `externally-managed-environment`, add `--break-system-packages`. If a network package such as `bird2`
or `keepalived` is missing, the network still starts without the feature that needs it.

**2. Start ONOS**

```bash
sudo docker run -d --restart unless-stopped --name onos -p 6653:6653 -p 8181:8181 -p 8101:8101 \
    -e ONOS_APPS=drivers,openflow,gui2 onosproject/onos:2.7.0
```

Put the ONOS REST account in `/etc/netlab/onos.env` as `ONOS_USER=...` and `ONOS_PASSWORD=...`, readable by root only.

**3. Install netlab-agent**

Edit `deploy/netlab-agent.service` and `deploy/netlab-cli` to match the path of the `backend` folder, and set `--owner` to the
Linux account that will run the backend. Remove the `RequiresMountsFor` line if you do not use a VMware shared folder.

```bash
sudo cp deploy/netlab-agent.service /etc/systemd/system/
sudo install -m 755 deploy/netlab-cli /usr/local/bin/
sudo systemctl daemon-reload
sudo systemctl enable --now netlab-agent
```

The service builds the network whenever the virtual machine starts. `sudo netlab-cli` opens a `mininet>` prompt on the running
network.

**4. Start the backend**

Set the token key and the administrator password before the first run. Otherwise the system uses the default password in
`app/config.py`, which is only suitable for a lab.

```bash
export JWT_SECRET="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export ADMIN_PASSWORD='<strong password>'
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

To start the backend with the virtual machine, install `deploy/netlab-backend.service` in the same way as step 3. Its
environment variables go in `~/.netadmin/backend.env`.

**5. Start the frontend**

Set `VM_URL` in `frontend/vite.config.js` to `http://<VM IP>:8000`, then run from the root of the repository:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173` and sign in with the administrator account.

**6. Connect a language model**

Run `ollama pull qwen2.5:3b`. In the website, open Hệ thống › Mô hình ngôn ngữ (LLM), enter `http://<Ollama IP>:11434/v1`, select
the model and press Thử (Test). If Ollama runs on another machine, set `OLLAMA_HOST=0.0.0.0` there. When the LLM cannot be
reached, the machine-learning model takes over and the user must confirm the result.

## Configuration

Every environment variable has a default. The full list is in `backend/app/config.py` and `backend/ibn/config.py`.

| Variable | Default | Meaning |
|---|---|---|
| `JWT_SECRET` | random | Key that signs login tokens |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD` | see `app/config.py` | First administrator account |
| `DB_PATH` | `~/.netadmin/netadmin.db` | Database file; do not put it in a shared folder |
| `APPROVAL_REQUIRED` | `1` | Changes need approval before deployment |
| `AUTO_ROLLBACK` | `1` | Return to the previous version when verification fails |
| `ASSURANCE_INTERVAL` | `30` | Seconds between configuration checks |
| `ASSURANCE_AUTO_FIX` | `1` | Repair configuration drift automatically |
| `SDWAN_INTERVAL` | `5` | Seconds between WAN measurements |

## Measurement tools

Run these in the `backend` folder while the network is up (the first one does not need the network):

```bash
python3 -m ibn.fulfillment.ingestion.nlu eval --loi
sudo python3 baselines/sdn_automation.py baselines/scenarios/enterprise6_campus5.json --repeat 5 --out results.csv
sudo python3 baselines/gateway_probe.py --minutes 10
python3 baselines/faults.py run baselines/faults/enterprise6.json
python3 baselines/sw01_eval.py
```

In order, they measure how accurately sentences are understood, measure the baseline that controls ONOS directly, measure
gateway interruption time, run labelled fault scenarios, and measure the prediction of WAN degradation.

The experiment with 100 requests in four scenarios is in [thuc_nghiem](thuc_nghiem/README.md).

## Limitations

- The network is emulated in one virtual machine and has not been tested on physical devices.
- The sentences used to train the parser are generated from templates in `backend/ibn/fulfillment/ingestion/nlu/dataset.py`, not taken from a standard dataset.
- The website uses plain HTTP without TLS. Use it in a lab only and do not expose its ports to the Internet.

## Troubleshooting

| Symptom | What to do |
|---|---|
| The website says the network is not running | Check `journalctl -u netlab-agent -b`, fix the error, then `sudo systemctl restart netlab-agent` |
| The network does not start after a sudden shutdown | Run `sudo mn -c`, then restart `netlab-agent` |
| The source code was just updated | `sudo systemctl restart netlab-agent netlab-backend` |
| `database is locked` | Keep `DB_PATH` on the virtual machine's own disk |
| Users are signed out whenever the backend restarts | Set a fixed `JWT_SECRET` |
| The website cannot reach the server | Check `VM_URL` and run uvicorn with `--host 0.0.0.0` |
