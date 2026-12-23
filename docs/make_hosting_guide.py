"""Build the SuuLink Voucher Wifi on MikroTik RouterOS 7 hosting guide (PDF)."""
import sys
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

OUT = sys.argv[1]

# ---- example values the reader replaces (kept in one place) ----
DOMAIN = "wifi.suulink.com"
PUBIP = "203.0.113.10"

NAVY = colors.HexColor("#14325c")
ACCENT = colors.HexColor("#1f6feb")
SOFT = colors.HexColor("#eef3fb")
WARN_BG = colors.HexColor("#fff4e5")
WARN_BD = colors.HexColor("#e8a33d")
CODE_BG = colors.HexColor("#f4f5f7")
GRID = colors.HexColor("#c9d3e0")

ss = getSampleStyleSheet()
body = ParagraphStyle("body", parent=ss["Normal"], fontName="Helvetica", fontSize=10, leading=14.2, spaceAfter=5)
small = ParagraphStyle("small", parent=body, fontSize=8.6, leading=11.5)
h1 = ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=16, leading=20, textColor=NAVY,
                    spaceBefore=6, spaceAfter=8)
h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=12, leading=16, textColor=NAVY,
                    spaceBefore=10, spaceAfter=4)
bullet = ParagraphStyle("bullet", parent=body, leftIndent=14, bulletIndent=3, spaceAfter=2.5)
cell = ParagraphStyle("cell", parent=body, fontSize=8.8, leading=11.5, spaceAfter=0)
cellb = ParagraphStyle("cellb", parent=cell, fontName="Helvetica-Bold", textColor=colors.white)
code_st = ParagraphStyle("code", fontName="Courier", fontSize=8.3, leading=10.6, textColor=colors.HexColor("#1b1f24"))

S = []


def P(t, st=body):
    S.append(Paragraph(t, st))


def B(items):
    for t in items:
        S.append(Paragraph(t, bullet, bulletText="\u2022"))
    S.append(Spacer(1, 3))


def code(txt):
    pre = Preformatted(txt.strip("\n"), code_st)
    t = Table([[pre]], colWidths=[170 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), CODE_BG),
                           ("BOX", (0, 0), (-1, -1), 0.5, GRID),
                           ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    S.append(t)
    S.append(Spacer(1, 6))


def box(title, txt, bg=SOFT, bd=ACCENT):
    inner = [Paragraph(f"<b>{title}</b>", body), Paragraph(txt, body)]
    t = Table([[inner]], colWidths=[170 * mm])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, bd),
                           ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 9),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    S.append(KeepTogether([t, Spacer(1, 8)]))


def table(rows, widths, head=True):
    data = []
    for i, r in enumerate(rows):
        st = cellb if (head and i == 0) else cell
        data.append([Paragraph(c, st) for c in r])
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if head else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
             ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]
    if head:
        style.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
        for i in range(2, len(rows), 2):
            style.append(("BACKGROUND", (0, i), (-1, i), SOFT))
    t.setStyle(TableStyle(style))
    S.append(t)
    S.append(Spacer(1, 8))


# ================= COVER =================
S.append(Spacer(1, 40 * mm))
S.append(Paragraph("SuuLink Voucher Wifi", ParagraphStyle("c1", parent=h1, fontSize=28, leading=34,
                                                         alignment=TA_CENTER)))
S.append(Paragraph("Hosting guide: MikroTik RouterOS 7 + your own domain and public IP",
                   ParagraphStyle("c2", parent=body, fontSize=14, leading=19, alignment=TA_CENTER,
                                  textColor=ACCENT)))
S.append(Spacer(1, 14 * mm))
S.append(Paragraph("Run the server as a container on the router, reach it as "
                   f"<b>https://{DOMAIN}</b>, and connect it to your hotspot routers.",
                   ParagraphStyle("c3", parent=body, fontSize=11, leading=16, alignment=TA_CENTER)))
S.append(Spacer(1, 50 * mm))
S.append(Paragraph("Developed by SuuLink - suulink.com<br/>Guide version 1.0 - December 2026",
                   ParagraphStyle("c4", parent=small, alignment=TA_CENTER, textColor=colors.grey)))
S.append(PageBreak())

# ================= 0. FILL-IN SHEET =================
P("0. Your values (fill in first)", h1)
P("Every command in this guide uses the example values below. Write your own values in the right column, "
  "then replace the example value wherever it appears in a command. Example values are shown in "
  "<font face='Courier'>monospace</font>.")
table([
    ["What", "Example used in this guide", "Your value"],
    ["Domain name for the panel and portal", f"<font face='Courier'>{DOMAIN}</font>", ""],
    ["Public (WAN) IP of your internet line", f"<font face='Courier'>{PUBIP}</font>", ""],
    ["Router identity (name)", "<font face='Courier'>GW-Main</font>", ""],
    ["Router LAN address / subnet", "<font face='Courier'>192.168.88.1 / 192.168.88.0/24</font>", ""],
    ["WAN interface list", "<font face='Courier'>WAN</font> (RouterOS default firewall)", ""],
    ["USB / disk name on the router", "<font face='Courier'>usb1</font> (sometimes disk1)", ""],
    ["Container network", "<font face='Courier'>172.17.0.0/24</font>, router = .1, app = .2, Caddy = .3", ""],
    ["CPU architecture of the router", "<font face='Courier'>arm64</font> (or amd64 for CHR / x86)", ""],
    ["Super admin password (new)", "<font face='Courier'>&lt;strong password&gt;</font>", ""],
    ["MV_SECRET_KEY (62 random chars)", "<font face='Courier'>&lt;generated in step 5&gt;</font>", ""],
], [58, 62, 50])
box("Find your public IP and check for CGNAT",
    "On the router run <font face='Courier'>/ip/address/print</font> and note the address on the WAN port. "
    "Then open whatismyip.com from a LAN PC. <b>If the two match</b>, you have a real public IP: follow Path A or B. "
    "<b>If they differ</b> (often 100.64.x.x, 10.x.x.x or 192.168.x.x on the WAN port), your ISP uses CGNAT and port "
    "forwarding cannot work: use Path C (Cloudflare Tunnel) or ask the ISP for a public IP.")

# ================= 1. CAN YOUR ROUTER HOST IT =================
P("1. Read this first: can your router host the server?", h1)
P("RouterOS 7 can run Linux containers (the <b>container</b> package, RouterOS 7.4 and later). MikroTik supports "
  "containers only on <b>arm, arm64 and x86</b> CPUs, and recommends a fast external disk (USB 3 / NVMe). "
  "SuuLink Voucher Wifi is a Python (FastAPI) server, so it needs an arm64 or x86 router with about 1 GB RAM.")
table([
    ["Router", "CPU", "RAM", "Can host the server?"],
    ["<b>hEX RB750Gr3 (your current router, ROS 6.47)</b>", "MMIPS", "256 MB",
     "<b>No.</b> Can be upgraded to ROS 7 but has no container support. Use Path B or C."],
    ["hEX S RB760iGS", "MMIPS", "256 MB", "No"],
    ["hEX refresh E50UG", "ARM (EN7562CT)", "512 MB",
     "Not practical: MikroTik allows only arm32v5 images on this CPU"],
    ["RB5009UG+S+IN", "ARM64", "1 GB", "<b>Yes - recommended</b> (USB 3.0 for the disk)"],
    ["hAP ax3", "ARM64", "1 GB", "Yes (USB 3.0)"],
    ["CCR2004 / CCR2116 / CCR2216", "ARM64", "4-16 GB", "Yes (use a USB or NVMe disk)"],
    ["CHR on a PC, mini PC or VPS", "x86-64", "any", "Yes (build the image for amd64)"],
], [55, 27, 18, 70])
from reportlab.platypus import CondPageBreak; S.append(CondPageBreak(45 * mm)); P("Choose your path:", h2)
table([
    ["Path", "When to use it", "Pages"],
    ["<b>A - Container on the router</b>", "You have (or will buy) an arm64/x86 RouterOS 7 router "
     "such as an RB5009, and a public IP. Everything runs in the router.", "Sections 2-10"],
    ["<b>B - Small server behind your hEX</b>", "You keep the hEX RB750Gr3. A mini PC, old laptop or "
     "Raspberry Pi 4/5 on the LAN runs the server; the MikroTik forwards your domain to it.", "Section 11"],
    ["<b>C - Cloudflare Tunnel</b>", "No public IP (CGNAT), or you don't want to open ports.", "Section 12"],
], [45, 100, 25])

S.append(Paragraph("How Path A fits together", h2))
code(f"""
  Phone / PC on the internet
  https://{DOMAIN}   (DNS A record -> {PUBIP})
        |
        v
  +-- RB5009 / hAP ax3 / CHR  (RouterOS 7, identity "GW-Main") ---------
  |  WAN {PUBIP}
  |    |  dst-nat tcp 80,443
  |    v
  |  [ Caddy container    172.17.0.3 ]   HTTPS certificate (Let's Encrypt)
  |    |  reverse proxy
  |    v
  |  [ SuuLink container  172.17.0.2:8000 ]   data on usb1/suulink/data
  |    |  RouterOS API 8728
  |    v
  |  bridge "containers" 172.17.0.1  =  this router (hotspot on LAN)
  +---------------------------------------------------------------------
        ^
        |  WireGuard VPN
  Remote sites (their routers are managed over the tunnel)
""")
S.append(PageBreak())

# ================= 2. DOMAIN =================
P("PATH A - Container on a RouterOS 7 router", ParagraphStyle("pa", parent=h1, textColor=ACCENT))
P("2. Point your domain at your public IP", h1)
P("At your domain registrar or DNS host (Hostinger, Cloudflare, Namecheap...), open the DNS zone of "
  "<b>suulink.com</b> and add:")
table([
    ["Type", "Name / Host", "Value / Points to", "TTL"],
    ["A", "wifi", PUBIP, "300"],
], [20, 40, 80, 30])
P(f"After a few minutes, <font face='Courier'>nslookup {DOMAIN}</font> on your PC must answer {PUBIP}.")
box("Dynamic public IP? Use MikroTik IP Cloud",
    "If your ISP changes the IP, let the router publish it: "
    "<font face='Courier'>/ip/cloud/set ddns-enabled=yes</font>, then "
    "<font face='Courier'>/ip/cloud/print</font> shows a name like "
    "<font face='Courier'>abcd1234.sn.mynetname.net</font>. Create a <b>CNAME</b> record "
    "<font face='Courier'>wifi -&gt; abcd1234.sn.mynetname.net</font> instead of the A record.")

# ================= 3. ROS 7 + container package =================
P("3. Upgrade to RouterOS 7 and install the container package", h1)
B(["Back up first: <font face='Courier'>/system/backup/save name=before-container</font> and "
   "<font face='Courier'>/export file=before-container</font>; download both files from <b>Files</b>.",
   "<b>System &gt; Packages &gt; Check For Updates</b>, channel <b>stable</b>, <b>Download&amp;Install</b>. "
   "The router reboots on the newest RouterOS 7.",
   "From mikrotik.com/download, download <b>Extra packages</b> for your CPU (ARM64 or x86) and the <b>exact same "
   "version</b> the router now runs. Unzip it and drag <font face='Courier'>container-7.xx-arm64.npk</font> into "
   "Winbox <b>Files</b>, then reboot.",
   "Check: <font face='Courier'>/system/package/print</font> lists <b>container</b>."])
P("Enable container mode (a security switch; it needs physical confirmation):", h2)
code("/system/device-mode/update container=yes")
P("Within 5 minutes, press the router's <b>reset button</b> briefly (or power-cycle a CHR / x86). "
  "Check with <font face='Courier'>/system/device-mode/print</font>: it must say <b>container: yes</b>.")

# ================= 4. disk + network =================
P("4. Prepare the disk and the container network", h1)
P("Plug a USB 3 drive (16 GB or more, it will be erased) into the router and format it as ext4:")
code("""
/disk/print
/disk/format-drive usb1 file-system=ext4 label=suulink
""")
P("Create a private bridge for the containers, give the app and Caddy an address each, and let them reach the "
  "internet. Adding the bridge to the <b>LAN</b> list lets the app reach the router's API (port 8728) through the "
  "default firewall.")
code("""
/interface/bridge/add name=containers
/ip/address/add address=172.17.0.1/24 interface=containers
/interface/veth/add name=veth-app   address=172.17.0.2/24 gateway=172.17.0.1
/interface/veth/add name=veth-caddy address=172.17.0.3/24 gateway=172.17.0.1
/interface/bridge/port/add bridge=containers interface=veth-app
/interface/bridge/port/add bridge=containers interface=veth-caddy
/interface/list/member/add list=LAN interface=containers
/ip/firewall/nat/add chain=srcnat src-address=172.17.0.0/24 action=masquerade comment="containers to internet"
/container/config/set registry-url=https://registry-1.docker.io tmpdir=usb1/pull
""")
S.append(PageBreak())

# ================= 5. Build image =================
P("5. Build the SuuLink image on your PC", h1)
P("The router can't build images, so build one on your Windows PC with <b>Docker Desktop</b> (install it from "
  "docker.com) and copy the file to the router. In PowerShell, from the project folder:")
code("""
cd C:\\workspace\\SuuProject\\meshvoucher\\meshvoucher
docker buildx build --platform linux/arm64 -t suulink-wifi:1.0 --output type=docker .
docker save suulink-wifi:1.0 -o suulink-wifi-arm64.tar
""")
B(["For CHR or another x86 router, use <font face='Courier'>--platform linux/amd64</font> instead.",
   "Drag <font face='Courier'>suulink-wifi-arm64.tar</font> (about 250 MB) into Winbox <b>Files</b>, onto "
   "<b>usb1</b>.",
   "If RouterOS later refuses the file, open Docker Desktop <b>Settings &gt; General</b>, untick <b>Use containerd "
   "for pulling and storing images</b>, then build and save again. RouterOS expects the classic "
   "<font face='Courier'>docker save</font> format."])
P("Generate the secret key (keep it safe: it also encrypts the router passwords stored in the app, so "
  "<b>never change it</b> after you add routers):", h2)
code("-join ((48..57)+(65..90)+(97..122) | Get-Random -Count 62 | ForEach-Object {[char]$_})")

# ================= 6. Run app container =================
P("6. Create and start the SuuLink container", h1)
P("Settings go in as environment variables; the database, uploads and backups go to the USB drive so they "
  "survive upgrades. SQLite is ideal on the router (no separate database container).")
code("""
/container/envs/add list=ENV_SUULINK key=MV_SECRET_KEY value="<your 62-char secret>"
/container/envs/add list=ENV_SUULINK key=MV_DATABASE_URL value="sqlite:////srv/data/meshvoucher.db"
/container/envs/add list=ENV_SUULINK key=MV_ROUTER_DRIVER value="live"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_USER value="superadmin"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_PASSWORD value="<strong password>"
/container/envs/add list=ENV_SUULINK key=MV_TRUSTED_PROXIES value="172.17.0.3"
/container/envs/add list=ENV_SUULINK key=MV_UPLOAD_DIR value="/srv/data/uploads"
/container/envs/add list=ENV_SUULINK key=MV_BACKUP_DIR value="/srv/data/backups"
/container/mounts/add list=MOUNT_SUULINK src=usb1/suulink/data dst=/srv/data

/container/add file=usb1/suulink-wifi-arm64.tar interface=veth-app \\
    root-dir=usb1/containers/suulink envlist=ENV_SUULINK mountlists=MOUNT_SUULINK \\
    name=suulink start-on-boot=yes logging=yes
/container/print          (wait until status=stopped: the image is extracted)
/container/start suulink
""")
B(["<b>Older RouterOS 7 builds</b> reject <font face='Courier'>list=</font> / "
   "<font face='Courier'>mountlists=</font>. Upgrade to the latest stable, or use "
   "<font face='Courier'>name=</font> on envs/mounts and <font face='Courier'>mounts=MOUNT_SUULINK</font> on "
   "<font face='Courier'>/container/add</font>.",
   "Watch the start-up in <b>Log</b> (topic <i>container</i>). You should see Uvicorn running on port 8000.",
   "If the log shows <i>Permission denied</i> on <font face='Courier'>/srv/data</font>: "
   "<font face='Courier'>/container/stop suulink</font>, "
   "<font face='Courier'>/container/set suulink user=0:0</font>, start again.",
   "Quick test from a LAN PC: open <font face='Courier'>http://172.17.0.2:8000/admin</font>. "
   "The router routes your LAN to the container network."])
S.append(PageBreak())

# ================= 7. HTTPS with Caddy =================
P("7. HTTPS on your domain with a Caddy container", h1)
P("Caddy fetches and renews a free Let's Encrypt certificate for your domain automatically and forwards traffic to "
  "the app. It needs no config file: the command line says everything.")
code(f"""
/container/mounts/add list=MOUNT_CADDY src=usb1/suulink/caddy-data dst=/data
/container/add remote-image=caddy:2 interface=veth-caddy root-dir=usb1/containers/caddy \\
    mountlists=MOUNT_CADDY dns=1.1.1.1 name=caddy start-on-boot=yes logging=yes \\
    cmd="caddy reverse-proxy --from {DOMAIN} --to 172.17.0.2:8000"
/container/start caddy
""")
P("Forward web ports from the internet to Caddy (never forward port 8000 itself):")
code("""
/ip/firewall/nat/add chain=dstnat in-interface-list=WAN protocol=tcp dst-port=80,443 \\
    action=dst-nat to-addresses=172.17.0.3 comment="SuuLink HTTPS"
""")
B(["Port 80 must be open from the internet too: Let's Encrypt checks it before issuing the certificate.",
   f"Within a minute the Caddy log shows <i>certificate obtained successfully</i>. Open "
   f"<b>https://{DOMAIN}/admin</b> from a phone on mobile data.",
   "The default RouterOS firewall already accepts this traffic (its forward rule only drops WAN traffic that "
   "is <i>not</i> dst-natted)."])

# ================= 8. LAN DNS + hotspot =================
P("8. Make the domain work inside your network and through the hotspot", h1)
P("LAN and hotspot users should reach the server directly, and hotspot users must be able to open the portal "
  "before they log in:")
code(f"""
/ip/dns/static/add name={DOMAIN} address=172.17.0.3
/ip/hotspot/walled-garden/add dst-host={DOMAIN} comment="SuuLink portal"
/ip/hotspot/walled-garden/ip/add dst-address=172.17.0.3 action=accept comment="SuuLink portal"
""")
P("Then create the API user the app will use to manage this router, limited to the app container:")
code("""
/ip/service/set api address=172.17.0.2/32,192.168.88.0/24
/user/group/add name=mv policy=read,write,api,test,policy,sensitive
/user/add name=meshvoucher group=mv password="<STRONG>" address=172.17.0.2/32
""")

# ================= 9. App setup =================
P("9. First login and app settings", h1)
B([f"Open <b>https://{DOMAIN}/admin</b>, sign in as <b>superadmin</b> with the password from step 6, and "
   "change it under your profile.",
   "<b>Moving from your current PC install?</b> On the old panel, <b>Settings &gt; Backup</b>: download a backup. "
   "On the new panel, restore it there. Restore it <b>before</b> adding routers.",
   f"<b>Settings &gt; Portal</b>: <b>Public URL of this server</b> = <font face='Courier'>https://{DOMAIN}</font>; "
   "<b>Server IP as seen from the routers</b> = <font face='Courier'>172.17.0.2</font>.",
   "<b>Sites &amp; Routers</b>: add site <i>GW-Main</i>, then a router of role <b>Gateway</b>, host "
   "<font face='Courier'>172.17.0.1</font>, port <font face='Courier'>8728</font>, user "
   "<font face='Courier'>meshvoucher</font>. Click <b>Test connection</b>.",
   "<b>Plans</b> &gt; create a plan, <b>Vouchers</b> &gt; generate, <b>Portal Designer</b> &gt; download the "
   "router files and upload them into the router's <font face='Courier'>hotspot/</font> folder.",
   "<b>Remote sites:</b> connect each remote router to GW-Main with WireGuard and add "
   "<font face='Courier'>172.17.0.0/24</font> to its peer's allowed-address. The app then reaches it on its "
   "WireGuard address, and its hotspot reaches the portal at 172.17.0.3."])

# ================= 10. Operate =================
P("10. Backups, updates and hardening", h1)
table([
    ["Task", "How"],
    ["Back up the app", "The app makes automatic backups in <font face='Courier'>usb1/suulink/data/backups</font>. "
     "Download them regularly from Winbox <b>Files</b> or from <b>Settings &gt; Backup</b>."],
    ["Update the app", "Build and upload a new tar (step 5), then: "
     "<font face='Courier'>/container/stop suulink</font>, <font face='Courier'>/container/remove suulink</font>, "
     "and run the same <font face='Courier'>/container/add</font> with the new file. Data on usb1 stays."],
    ["Update RouterOS", "Always upgrade the <b>container</b> package to the same version as RouterOS."],
    ["Limit RAM (optional)", "<font face='Courier'>/container/config/set ram-high=512M</font> keeps the router "
     "responsive if the app misbehaves."],
    ["Hardening", "Keep Winbox, SSH and API closed to the WAN (default firewall). Never forward 8000 or 8728. Use a "
     "strong super-admin password. Don't change MV_SECRET_KEY."],
], [38, 132])
S.append(PageBreak())

# ================= 11. PATH B =================
P("PATH B - Keep your hEX, run the server on a small PC", ParagraphStyle("pb", parent=h1, textColor=ACCENT))
P("11. Server on the LAN, MikroTik forwards the domain", h1)
P("This works with your current <b>hEX RB750Gr3 on RouterOS 6.47</b> and on RouterOS 7 (the commands below use the "
  "space syntax, which both versions accept). Use any always-on machine: a mini PC, old laptop, or a "
  "Raspberry Pi 4/5 with 2 GB+ RAM. In this example it gets <font face='Courier'>192.168.88.10</font>.")
P("On the server (Linux with Docker is easiest):", h2)
B(["Copy the project, then <font face='Courier'>cp .env.example .env</font> and set MV_SECRET_KEY, the DB "
   "password and the super-admin password.",
   "Set <font face='Courier'>MV_TRUSTED_PROXIES=172.16.0.0/12</font> (Caddy runs on the Docker host).",
   "<font face='Courier'>docker compose up -d --build</font>, then install Caddy on the host with this "
   "<font face='Courier'>/etc/caddy/Caddyfile</font>:"])
code(f"""
{DOMAIN} {{
    reverse_proxy 127.0.0.1:8000
}}
""")
P("On the MikroTik (hEX):", h2)
code(f"""
/ip dhcp-server lease add address=192.168.88.10 mac-address=<SERVER-MAC> server=defconf
/ip firewall nat add chain=dstnat in-interface-list=WAN protocol=tcp dst-port=80,443 \\
    action=dst-nat to-addresses=192.168.88.10 comment="SuuLink HTTPS"
/ip dns static add name={DOMAIN} address=192.168.88.10
/ip hotspot walled-garden add dst-host={DOMAIN}
/ip hotspot walled-garden ip add dst-address=192.168.88.10 action=accept
/ip service set api address=192.168.88.10/32
/user group add name=mv policy=read,write,api,test,policy,sensitive
/user add name=meshvoucher group=mv password="<STRONG>" address=192.168.88.10/32
""")
B(["DNS record as in section 2 (A record <font face='Courier'>wifi -&gt; " + PUBIP + "</font>).",
   "In the app: router host <font face='Courier'>192.168.88.1</font>, Public URL "
   f"<font face='Courier'>https://{DOMAIN}</font>, server IP <font face='Courier'>192.168.88.10</font>.",
   "Keep the server off the hotspot network (on a LAN port that is not a hotspot interface), "
   "or add it to <font face='Courier'>/ip hotspot ip-binding</font> as <i>bypassed</i>."])

# ================= 12. PATH C =================
P("PATH C - No public IP: Cloudflare Tunnel", ParagraphStyle("pc", parent=h1, textColor=ACCENT))
P("12. Publish the server without opening any port", h1)
P("The tunnel makes an outgoing connection to Cloudflare, so it works behind CGNAT. Your domain's DNS must be "
  "managed by Cloudflare (free plan).")
B(["Cloudflare dashboard &gt; <b>Zero Trust &gt; Networks &gt; Tunnels</b> &gt; create a tunnel and copy its "
   "<b>token</b>.",
   f"Add a <b>public hostname</b>: <font face='Courier'>{DOMAIN}</font> -&gt; service "
   "<font face='Courier'>http://172.17.0.2:8000</font> (Path A) or "
   "<font face='Courier'>http://localhost:8000</font> (Path B server).",
   "Skip Caddy and the 80/443 dst-nat: Cloudflare provides HTTPS."])
P("On an arm64/x86 RouterOS 7 router, next to the SuuLink container:", h2)
code("""
/interface/veth/add name=veth-cf address=172.17.0.4/24 gateway=172.17.0.1
/interface/bridge/port/add bridge=containers interface=veth-cf
/container/add remote-image=cloudflare/cloudflared:latest interface=veth-cf \\
    root-dir=usb1/containers/cloudflared dns=1.1.1.1 name=cloudflared start-on-boot=yes logging=yes \\
    cmd="tunnel --no-autoupdate run --token <YOUR-TUNNEL-TOKEN>"
/container/start cloudflared
""")
P("Then set <font face='Courier'>MV_TRUSTED_PROXIES=172.17.0.4</font> in ENV_SUULINK and restart the app. On a PC "
  "server, the project's <font face='Courier'>scripts\\start-remote.ps1</font> starts a temporary tunnel; for your "
  "own domain, use the named tunnel above.")
S.append(PageBreak())

# ================= 13. Troubleshooting =================
P("13. Troubleshooting", h1)
table([
    ["Symptom", "Cause and fix"],
    ["<font face='Courier'>/container/add</font> fails: unknown command",
     "Container package missing or not the same version as RouterOS (section 3)."],
    ["Container stays <i>stopped</i> / error on start",
     "device-mode not confirmed (<font face='Courier'>/system/device-mode/print</font>), or image built for the "
     "wrong CPU (arm64 vs amd64). Check Log, topic container."],
    ["Import fails with an archive error", "Rebuild with containerd image store off (section 5)."],
    ["Caddy cannot get a certificate", f"DNS doesn't point to {PUBIP} yet, port 80 not forwarded, ISP blocks port "
     "80, or CGNAT (use Path C)."],
    ["Domain works on mobile data but not on the LAN", "Static DNS entry missing (section 8), or LAN clients "
     "don't use the router as DNS."],
    ["Hotspot users can't open the portal before login", "Walled-garden entries missing (section 8)."],
    ["Test connection fails in the panel", "API service address list, user address restriction, or the "
     "containers bridge not in the LAN interface list (sections 4 and 8)."],
    ["All visitors show the same IP / get banned together", "MV_TRUSTED_PROXIES doesn't match the proxy "
     "address (172.17.0.3 for Caddy, 172.17.0.4 for cloudflared)."],
    ["Router passwords stop working after a reinstall", "MV_SECRET_KEY changed. Put the original key back."],
], [62, 108])

# ================= 14. Checklist =================
P("14. Go-live checklist", h1)
for t in [
    "Router is arm64/x86 on RouterOS 7, container package installed, device-mode container: yes (Path A)",
    f"DNS: {DOMAIN} resolves to your public IP (or the Cloudflare tunnel is healthy)",
    "USB disk is ext4; app data mounted at usb1/suulink/data",
    "MV_SECRET_KEY set, written down safely, never changed",
    "Super-admin password changed after the first login",
    f"https://{DOMAIN}/admin opens with a valid padlock from mobile data",
    "Port 8000 and the RouterOS API are NOT reachable from the internet",
    "Static DNS + hotspot walled garden added for the domain",
    "Public URL and server IP set in Settings > Portal",
    "Test connection succeeds for every router; a test voucher logs in on the hotspot",
    "A backup has been downloaded off the router",
]:
    S.append(Paragraph("[  ]  " + t, bullet))


def deco(c, doc):
    if doc.page == 1:
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, A4[1] - 18 * mm, A4[0], 18 * mm, fill=1, stroke=0)
        c.restoreState()
        return
    c.saveState()
    c.setStrokeColor(GRID)
    c.line(20 * mm, A4[1] - 14 * mm, A4[0] - 20 * mm, A4[1] - 14 * mm)
    c.setFont("Helvetica", 8)
    c.setFillColor(colors.grey)
    c.drawString(20 * mm, A4[1] - 12 * mm, "SuuLink Voucher Wifi - Hosting on MikroTik RouterOS 7")
    c.drawRightString(A4[0] - 20 * mm, 12 * mm, f"Page {doc.page}")
    c.restoreState()


doc = SimpleDocTemplate(OUT, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=20 * mm,
                        bottomMargin=20 * mm, title="SuuLink Voucher Wifi - Hosting on MikroTik RouterOS 7",
                        author="SuuLink", subject="Deployment guide")
doc.build(S, onFirstPage=deco, onLaterPages=deco)
print("ok", OUT)
