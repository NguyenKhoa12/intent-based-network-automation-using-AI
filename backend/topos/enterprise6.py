"""Mạng doanh nghiệp 6 site: trụ sở, bốn chi nhánh và trung tâm dữ liệu dự phòng, mỗi site một kiến trúc mạng, nối nhau qua SD-WAN."""
from mininet.link import TCLink
from mininet.topo import Topo

CAMPUSES = (
    (1, 'CN1', 'Flat', 'Chi nhánh nhỏ', ('internet', 'lte')),
    (2, 'CN2', 'Two-Tier', 'Chi nhánh vừa', ('mpls', 'internet', 'lte')),
    (3, 'CN3', 'Three-Tier', 'Chi nhánh lớn', ('mpls', 'internet', 'lte')),
    (4, 'CN4', 'VXLAN', 'Trung tâm dữ liệu dự phòng', ('mpls', 'internet', 'lte')),
    (5, 'CN5', 'SDN', 'Chi nhánh SDN', ('mpls', 'internet', 'lte')),
    (6, 'HQ', 'Intent-Based', 'Trụ sở', ('mpls', 'internet', 'lte')),
)
HUB = 6
SITE_INFO = {
    'HQ': ('Trụ sở chính Hà Nội', 'Hà Nội', 'Việt Nam', 'hq'),
    'CN1': ('Chi nhánh Hải Phòng', 'Hải Phòng', 'Việt Nam', 'branch'),
    'CN2': ('Chi nhánh Đà Nẵng', 'Đà Nẵng', 'Việt Nam', 'branch'),
    'CN3': ('Chi nhánh TP. Hồ Chí Minh', 'TP. Hồ Chí Minh', 'Việt Nam', 'branch'),
    'CN4': ('Trung tâm dữ liệu dự phòng Hòa Lạc', 'Hà Nội (Hòa Lạc)', 'Việt Nam', 'dc'),
    'CN5': ('Chi nhánh Quy Nhơn', 'Quy Nhơn', 'Việt Nam', 'branch'),
}
LAN_MODELS = {'VXLAN': 'VXLAN Fabric', 'SDN': 'SDN Automation', 'Intent-Based': 'Intent-Based AI'}
sites = {site: {'name': SITE_INFO[site][0], 'city': SITE_INFO[site][1], 'country': SITE_INFO[site][2],
                'kind': SITE_INFO[site][3], 'role': role, 'lan_model': LAN_MODELS.get(short, short)}
         for _k, site, short, role, _wans in CAMPUSES}
WANS = {'mpls': ('mpls', 'MPLS', 1), 'internet': ('inet', 'Internet', 2), 'lte': ('lte', 'LTE/4G', 3)}
WAN_BLOCKS = {'mpls': '172.16.1', 'internet': '198.51.100', 'lte': '100.64.0'}
ISP_P2P = {'internet': ('192.0.2.1/30', '192.0.2.2/30'), 'lte': ('192.0.2.5/30', '192.0.2.6/30')}
WAN_LINKS = {
    'HQ': {'mpls': {'bw': 200, 'delay': '1ms'}, 'internet': {'bw': 400, 'delay': '1ms'}, 'lte': {'bw': 100, 'delay': '1ms'}},
    'CN1': {'internet': {'bw': 30, 'delay': '4ms', 'jitter': '3ms'},
            'lte': {'bw': 10, 'delay': '25ms', 'jitter': '8ms', 'loss': 0.5}},
    'CN2': {'mpls': {'bw': 20, 'delay': '6ms', 'jitter': '1ms'}, 'internet': {'bw': 50, 'delay': '12ms', 'jitter': '3ms'},
            'lte': {'bw': 10, 'delay': '30ms', 'jitter': '8ms', 'loss': 0.5}},
    'CN3': {'mpls': {'bw': 50, 'delay': '12ms', 'jitter': '1ms'}, 'internet': {'bw': 100, 'delay': '20ms', 'jitter': '4ms'},
            'lte': {'bw': 20, 'delay': '35ms', 'jitter': '8ms', 'loss': 0.5}},
    'CN4': {'mpls': {'bw': 100, 'delay': '2ms', 'jitter': '1ms'}, 'internet': {'bw': 100, 'delay': '4ms', 'jitter': '2ms'},
            'lte': {'bw': 20, 'delay': '20ms', 'jitter': '8ms', 'loss': 0.5}},
    'CN5': {'mpls': {'bw': 20, 'delay': '9ms', 'jitter': '1ms'}, 'internet': {'bw': 50, 'delay': '16ms', 'jitter': '4ms'},
            'lte': {'bw': 10, 'delay': '32ms', 'jitter': '8ms', 'loss': 0.5}},
}
ISP_LINK = {'delay': '5ms'}
ISP_WANS = ('internet', 'lte')

VLANS = {10: ('Server Farm', 'server'), 30: ('IT', 'it'), 40: ('Nhân sự', 'hr'), 50: ('Kế toán', 'acct'), 60: ('Kinh doanh', 'sales'),
         70: ('Ban giám đốc', 'exec'), 80: ('Thoại IP', 'voice'), 90: ('Camera', 'cctv'), 99: ('Quản trị', 'mgmt'),
         100: ('Máy in', 'print'), 110: ('Khách (Wi-Fi)', 'guest')}
LABELS = {
    1: ['PC CN1-1', 'PC CN1-2', 'PC CN1-3', 'Laptop CN1-4', 'Điện thoại IP CN1', 'Máy in CN1'],
    2: [('PC Kinh doanh CN2-1', 60), ('PC Kinh doanh CN2-2', 60), ('PC Kế toán CN2', 50), ('Điện thoại IP CN2', 80),
        ('Máy in CN2', 100), ('Camera IP CN2', 90)],
    3: [('PC Kinh doanh CN3-1', 60), ('PC Kinh doanh CN3-2', 60), ('Điện thoại IP CN3', 80), ('PC Kế toán CN3', 50),
        ('PC Nhân sự CN3', 40), ('Máy in CN3', 100)],
    4: ['DR ERP (bản sao)', 'DR CSDL (bản sao)', 'DR Sao lưu 1', 'DR Sao lưu 2', 'DR Tệp (bản sao)', 'DR AD/DNS phụ',
        'DR Web nội bộ', 'DR Giám sát (NMS)'],
    5: [('PC Kinh doanh CN5-1', 60), ('PC Kinh doanh CN5-2', 60), ('PC IT CN5', 30), ('Điện thoại IP CN5', 80)],
}
FLOORS = {1: ('Kinh doanh', 60), 2: ('Kế toán', 50), 3: ('Nhân sự', 40), 4: ('IT', 30)}
EXEC_PC = (3, 3, 'Ban giám đốc', 70)
EXTRAS = (
    (3, 'acc1', 'PC IT CN3', 30), (3, 'acc1', 'Camera IP CN3', 90), (3, 'acc2', 'Wi-Fi khách CN3', 110),
    (6, 'acc1', 'Điện thoại IP tầng 1', 80), (6, 'acc1', 'Camera sảnh', 90), (6, 'acc1', 'Wi-Fi khách sảnh', 110),
    (6, 'acc2', 'Máy in tầng 2', 100), (6, 'acc3', 'Điện thoại IP tầng 3', 80), (6, 'acc4', 'Máy in tầng 4', 100),
    (6, 'acc4', 'Camera tầng 4', 90), (6, 'acc4', 'Máy quản trị (NOC)', 99),
)
EXTRA_DOT1X = {'Máy quản trị (NOC)': 'trusted'}
LATE_GUESTS = ((6, 'acc3', 'Wi-Fi khách tầng 3', 44),)
SERVERS = ((101, 'SRV AD/DNS/DHCP'), (102, 'SRV Tệp'), (103, 'SRV ERP'), (104, 'SRV Tổng đài IP'),
           (105, 'SRV Họp video'), (106, 'SRV Sao lưu'))
NVR = (107, 'SRV Ghi hình (NVR)')
SYSLOG = (108, 'SRV Nhật ký (Syslog)')
DOT1X = (('acc3', 150, 'PC 802.1X Nhân sự', 'trusted'), ('acc3', 151, 'Máy lạ (chưa có chứng thư)', 'rogue'))
DOT1X_VLAN = 40
DMZ = ((201, 'DMZ Web công khai', 'web'), (202, 'DMZ Mail', 'mail'), (203, 'DMZ Web công khai 2', 'web'))
SERVER_NET, DMZ_NET = 10, 20
SERVERS_B = (103, 104)
ZONE_PORT = 5
STANDBY_PORT = 4
LAN_ZONES = {1: 'lan', 4: 'dr'}
DNS_NAMES = {
    'SRV AD/DNS/DHCP': 'ad', 'SRV Tệp': 'files', 'SRV ERP': 'erp', 'SRV Tổng đài IP': 'pbx', 'SRV Họp video': 'meet',
    'SRV Sao lưu': 'backup', 'DMZ Web công khai': 'www', 'DMZ Web công khai 2': 'www2', 'DMZ Mail': 'mail',
    'DR ERP (bản sao)': 'dr-erp', 'DR CSDL (bản sao)': 'dr-db', 'DR Sao lưu 1': 'dr-backup1', 'DR Sao lưu 2': 'dr-backup2',
    'DR Tệp (bản sao)': 'dr-files', 'DR AD/DNS phụ': 'dr-ad', 'DR Web nội bộ': 'dr-web', 'DR Giám sát (NMS)': 'nms',
    'SRV Ghi hình (NVR)': 'nvr', 'Máy quản trị (NOC)': 'noc', 'SRV Nhật ký (Syslog)': 'syslog',
}
HOST_SERVICES = {'SRV AD/DNS/DHCP': ('dns', 'dhcp'), 'DR AD/DNS phụ': ('dns',)}
DHCP = {'HQ': 'relay', 'CN1': 'local', 'CN2': 'local', 'CN3': 'local', 'CN5': 'local'}
HA = {'name': 'r6b', 'wans': ('lte',), 'transit': ('10.6.255.1/30', '10.6.255.2/30'), 'vip': 1, 'master': 2, 'backup': 3,
      'priority': (200, 100), 'port': 6}
L3_CORE = True
L3 = {'names': ('c6l3s1', 'c6l3s2'), 'native': (4, 5), 'svi': (2, 3), 'priority': (200, 100)}


def _dpid(campus, i):
    """Tên switch không có dạng s1, s2 nên phải tự đặt DPID: 0xC<campus><thứ tự>, vd. c6acc4 = 0xc67."""
    return '%016x' % (0xC00 + campus * 0x10 + i)


class Enterprise6Topo(Topo):
    def build(self):
        """Dựng sơ đồ enterprise6: LAN 6 campus, máy thêm, router biên có VLAN, đường WAN nhà mạng và ISP"""
        self._count = {'all': 0}
        self._zones = {}
        self._vlans = {}
        self._backup_edges = {}
        self._standby = {}
        wan_sw = {w: self.addHost(name, ip=None, wan=w, label=f'{label} (nhà mạng)') for w, (name, label, _) in WANS.items()}
        builders = {1: self._flat, 2: self._two_tier, 3: self._three_tier, 4: self._vxlan, 5: self._sdn,
                    6: self._intent_based}
        lans = {k: builders[k](k) for k, *_ in CAMPUSES}
        for k, sw, label, vlan in EXTRAS:
            self._host(k, f'c{k}{sw}', label=label, vlan=vlan, dot1x=EXTRA_DOT1X.get(label))
        self._host(HUB, f'c{HUB}srvacc2', label=NVR[1], last=NVR[0], vlan=SERVER_NET)
        self._host(HUB, f'c{HUB}srvacc2', label=SYSLOG[1], last=SYSLOG[0], vlan=SERVER_NET)
        for sw, last, label, role in DOT1X:
            self._host(HUB, f'c{HUB}{sw}', label=label, last=last, vlan=DOT1X_VLAN, dot1x=role)
        for k, site, short, role, wans in CAMPUSES:
            host = HA['master'] if k == HUB else 1
            zones, vips = self._zones.get(k, ((), ()))
            segments = tuple((v, VLANS[v][0], VLANS[v][1], f'10.{k}.{v}.{host}/24') for v in sorted(self._vlans.get(k, ())))
            ha = {'ha': {'priority': HA['priority'][0], 'vip': HA['vip']}} if k == HUB else {}
            router = self.addHost(f'r{k}', ip=f'10.{k}.0.{host}/24', sdwan='hub' if k == HUB else 'branch', site=site,
                                  label=f'R{k} · {role} ({short})', **({'vips': vips} if vips else {}),
                                  **({'segments': segments} if segments else {}),
                                  **({'dhcp': DHCP[site]} if site in DHCP else {}), **ha)
            self.addLink(router, lans[k], port1=0, **({'params1': {'zone': LAN_ZONES[k]}} if k in LAN_ZONES else {}))
            for port, (zone, sw, net) in enumerate(zones, ZONE_PORT):
                self.addLink(router, sw, port1=port, params1={'ip': f'10.{k}.{net}.{host}/24', 'zone': zone})
            backup = self._backup(k, site, router, lans[k]) if k == HUB else None
            for w in wans:
                self._wan(backup if backup and w in HA['wans'] else router, k, site, w, wan_sw[w])
            if k in self._standby:
                self.addLink(router, self._standby[k], port1=STANDBY_PORT, params1={'standby': True})
            for port, (zone, sw, net) in enumerate(zones if backup else (), ZONE_PORT):
                self.addLink(backup, sw, port1=port, params1={'ip': f'10.{k}.{net}.{HA["backup"]}/32'})
        isp = self.addHost('isp1', ip=None, internet=True, label='Internet (công cộng)')
        for port, w in enumerate(ISP_WANS):
            provider, mine = ISP_P2P[w]
            self.addLink(isp, wan_sw[w], port1=port, port2=0, cls=TCLink, params1={'ip': mine}, params2={'ip': provider},
                         **ISP_LINK)
        for k, sw, label, last in LATE_GUESTS:
            self._host(k, f'c{k}{sw}', label=label, last=last, vlan=110)

    def _wan(self, router, k, site, w, provider):
        """Đường WAN của router campus k tới router nhà mạng: đoạn /30 (nhà mạng .4k+1, router .4k+2), địa chỉ overlay GRE 10.200.<loại>.<k>"""
        n, base = WANS[w][2], WAN_BLOCKS[w]
        self.addLink(router, provider, port1=n, port2=k, cls=TCLink,
                     params1={'ip': f'{base}.{4 * k + 2}/30', 'overlay': f'10.200.{n}.{k}/24'},
                     params2={'ip': f'{base}.{4 * k + 1}/30'}, **WAN_LINKS[site][w])

    def _backup(self, k, site, master, lan):
        """Router biên dự phòng của trụ sở: chung LAN và VLAN với router chính (VRRP), nối thẳng router chính (OSPF), giữ đường 4G"""
        backup = self.addHost(HA['name'], ip=f'10.{k}.0.{HA["backup"]}/{24 if L3_CORE else 32}', site=site,
                              label=f'R{k}B · Trụ sở, router dự phòng (4G)',
                              ha={'role': 'backup', 'peer': f'r{k}', 'priority': HA['priority'][1]},
                              **({'dhcp': DHCP[site]} if site in DHCP else {}))
        self.addLink(backup, self._backup_edges.get(k, lan), port1=0)
        self.addLink(master, backup, port1=HA['port'], port2=1, params1={'ip': HA['transit'][0], 'transit': True},
                     params2={'ip': HA['transit'][1], 'transit': True})
        return backup

    def _host(self, k, switch, label=None, last=None, net=0, vlan=None, dot1x=None):
        """Thêm một host vào switch, IP 10.<campus>.<VLAN hoặc dải>.<số>, gateway là cổng router của dải đó; trả về IP."""
        self._count['all'] += 1
        i = self._count[k] = self._count.get(k, 0) + 1
        labels = LABELS.get(k, [])
        item = labels[i - 1] if i <= len(labels) else None
        if isinstance(item, tuple) and label is None:
            label, vlan = item
        label = label or item or f'PC C{k}-{i}'
        if vlan is not None:
            net = vlan
            self._vlans.setdefault(k, set()).add(vlan)
        ip = f'10.{k}.{net}.{last or 10 + i}'
        extra = {**({'dns': DNS_NAMES[label]} if label in DNS_NAMES else {}),
                 **({'services': HOST_SERVICES[label]} if label in HOST_SERVICES else {}),
                 **({'vlan': vlan} if vlan is not None else {}), **({'dot1x': dot1x} if dot1x else {})}
        h = self.addHost(f"h{self._count['all']}", ip=f'{ip}/24', defaultRoute=f'via 10.{k}.{net}.1', label=label, **extra)
        self.addLink(switch, h)
        return ip

    def _flat(self, k):
        """Mỗi hàm dựng một campus, trả về switch nối router biên của campus đó"""
        sw = self.addSwitch(f'c{k}sw1', dpid=_dpid(k, 1), label='Switch (Flat) · chi nhánh nhỏ')
        for _ in range(6):
            self._host(k, sw)
        return sw

    def _two_tier(self, k):
        """Campus Two-Tier: collapsed core và 3 switch access (access 1 gộp 2 đường LACP)"""
        core = self.addSwitch(f'c{k}core1', dpid=_dpid(k, 1), label='Collapsed Core (Two-Tier)')
        for a in range(1, 4):
            acc = self.addSwitch(f'c{k}acc{a}', dpid=_dpid(k, 1 + a), label=f'Access {a} (Two-Tier)')
            for _ in range(2 if a == 1 else 1):
                self.addLink(core, acc, **({'params1': {'lag': 'po1'}, 'params2': {'lag': 'po1'}} if a == 1 else {}))
            for _ in range(2):
                self._host(k, acc)
        return core

    def _three_tier(self, k):
        """Campus Three-Tier: 2 core, 2 distribution, 2 access có đường dự phòng chạy STP"""
        cores = [self.addSwitch(f'c{k}core{c}', dpid=_dpid(k, c), stp=True, stp_priority=4096 * c,
                                label=f'Core {c} (Three-Tier)') for c in (1, 2)]
        dists = [self.addSwitch(f'c{k}dist{d}', dpid=_dpid(k, 2 + d), stp=True, label=f'Distribution {d} (Three-Tier)')
                 for d in (1, 2)]
        accs = [self.addSwitch(f'c{k}acc{a}', dpid=_dpid(k, 4 + a), stp=True, label=f'Access {a} (Three-Tier)')
                for a in (1, 2)]
        self._standby[k] = cores[1]
        self.addLink(cores[0], cores[1])
        for uppers, lowers in ((cores, dists), (dists, accs)):
            for up in uppers:
                for low in lowers:
                    self.addLink(up, low)
        for acc in accs:
            for _ in range(3):
                self._host(k, acc)
        return cores[0]

    def _vxlan(self, k):
        """Campus VXLAN: 2 spine và 4 leaf có VTEP"""
        spines = [self.addHost(f'c{k}spine{s}', ip=None, fabric='spine', label=f'Spine {s} (DR)') for s in (1, 2)]
        leaves = []
        for v in range(1, 5):
            vtep = self.addHost(f'c{k}vtep{v}', ip=None, fabric='vtep', loopback=f'10.255.0.{v}', label=f'VTEP {v}')
            leaf = self.addSwitch(f'c{k}leaf{v}', dpid=_dpid(k, v), label=f'Leaf {v}' + (' (border)' if v == 1 else ''))
            self.addLink(vtep, leaf, port1=0)
            for s, spine in enumerate(spines, 1):
                base = 4 * (v - 1)
                self.addLink(spine, vtep, port1=v - 1, port2=s,
                             params1={'ip': f'10.250.{s}.{base + 1}/30'}, params2={'ip': f'10.250.{s}.{base + 2}/30'})
            for _ in range(2):
                self._host(k, leaf)
            leaves.append(leaf)
        return leaves[0]

    def _sdn(self, k):
        """Campus SDN: 3 switch do ONOS điều khiển"""
        root = self.addSwitch(f'c{k}s1', dpid=_dpid(k, 1), sdn='onos', label='Switch 1 (SDN)')
        for j in (2, 3):
            sw = self.addSwitch(f'c{k}s{j}', dpid=_dpid(k, j), sdn='onos', label=f'Switch {j} (SDN)')
            self.addLink(root, sw)
            for _ in range(2):
                self._host(k, sw)
        return root

    def _intent_based(self, k):
        """Trụ sở Intent-Based hai lớp: 2 core và bốn khối switch, mỗi khối một cặp nối nhau; core định tuyến VLAN khi bật L3_CORE"""
        def switch(name, i, label, **kw):
            """Một switch của trụ sở: nối ONOS, chạy STP, DPID theo thứ tự i"""
            return self.addSwitch(f'c{k}{name}', dpid=_dpid(k, i), sdn='onos', stp=True, label=label, **kw)

        layer = ', lớp 3' if L3_CORE else ''
        cores = [switch('core1', 1, f'Core 1 (Intent-Based{layer})', stp_priority=4096),
                 switch('core2', 8, f'Core 2 (Intent-Based{layer})', stp_priority=8192)]
        accs = {}
        for floor, (dept, vlan) in FLOORS.items():
            acc = accs[floor] = switch(f'acc{floor}', 3 + floor, f'Access tầng {floor}')
            self.addLink(cores[(floor - 1) % 2], acc)
            for j in (1, 2, 3):
                name, v = (EXEC_PC[2], EXEC_PC[3]) if (floor, j) == EXEC_PC[:2] else (dept, vlan)
                self._host(k, acc, label=f'PC {floor}{j:02d} ({name})', vlan=v)
        for low in (1, 3):
            self.addLink(accs[low], accs[low + 1])
        self.addLink(cores[0], cores[1])
        srvs = [switch('srvacc1', 10, 'Server Farm 1 (VLAN 10)'), switch('srvacc2', 13, 'Server Farm 2 (VLAN 10)')]
        for core, srv in zip(cores, srvs):
            self.addLink(core, srv)
        self.addLink(srvs[0], srvs[1])
        for last, label in SERVERS:
            self._host(k, srvs[1 if last in SERVERS_B else 0], label=label, last=last, vlan=SERVER_NET)
        edge = switch('edist1', 9, 'Switch biên 1 (router chính)')
        edge2 = switch('edist2', 12, 'Switch biên 2 (router dự phòng)')
        for core, sw in zip(cores, (edge, edge2)):
            self.addLink(core, sw)
        self.addLink(edge, edge2)
        self._backup_edges[k] = edge2
        dmz = switch('dmzacc1', 11, 'DMZ')
        vips = tuple((service, self._host(k, dmz, label=label, last=last, net=DMZ_NET)) for last, label, service in DMZ)
        self._zones[k] = ((('dmz', dmz, DMZ_NET),), vips)
        if L3_CORE:
            self._l3_cores(k, cores)
        return edge

    def _l3_cores(self, k, cores):
        """Switch lõi lớp 3 của trụ sở: mỗi core một nút định tuyến (SVI mọi VLAN, VRRP gateway .1, OSPF với router biên, ACL liên VLAN) nối trunk vào core"""
        for i, core in enumerate(cores):
            node = self.addHost(L3['names'][i], ip=f'10.{k}.0.{L3["native"][i]}/24',
                                label=f'Core {i + 1} · định tuyến lớp 3 (SVI, VRRP, OSPF)',
                                l3core={'switch': core, 'edge': f'r{k}', 'priority': L3['priority'][i], 'host': L3['svi'][i]})
            self.addLink(node, core, port1=0)


topos = {'enterprise6': Enterprise6Topo}

intents = [
    'Tạo LAN DuAn 10.1.20.0/24 cho h1, h2',
    'Tạo LAN DaoTao 10.1.120.0/24 cho h5, h6',
    'Định tuyến giữa LAN DuAn và LAN DaoTao',
    'Tạo VLAN 130 tên KhoHang cho h3, h4',
    'Chặn h32 truy cập h31',
    'Chặn h49 truy cập h45',
    'Cho phép Khách truy cập Máy in',
    'Chỉ cho phép IT truy cập Camera',
    'Cho phép IT truy cập DMZ qua ssh tại trụ sở',
    'Giới hạn băng thông h57, h54 5 Mbps',
    'Bảo đảm tối thiểu 20 Mbps cho h46, ưu tiên cao',
    'Thoại tại CN3 đi MPLS, dự phòng Internet, trễ 60 ms, jitter 10 ms, mất gói 2%',
    'Họp video tại mọi chi nhánh đi MPLS',
    'Web tại mọi chi nhánh đi Internet, dự phòng LTE',
    'Sao lưu tại CN4 đi MPLS, dự phòng Internet',
]
