"""Build the SuuLink Voucher Wifi on MikroTik RouterOS 7 hosting guide (PDF)."""
import sys
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (CondPageBreak, KeepTogether, PageBreak, Paragraph, Preformatted, SimpleDocTemplate,
                                Spacer, Table, TableStyle)

OUT = sys.argv[1]

# ---- example values the reader replaces (kept in one place) ----
DOMAIN = "wifi.suulink.com"
PUBIP = "203.0.113.10"
IMAGE = "edii2024/suulink-wifi:latest"  # built by .github/workflows/image.yml, on ghcr.io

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
S.append(Paragraph("Hosting guide: MikroTik RouterOS 7 + your own domain",
                   ParagraphStyle("c2", parent=body, fontSize=14, leading=19, alignment=TA_CENTER,
                                  textColor=ACCENT)))
S.append(Spacer(1, 14 * mm))
S.append(Paragraph("Run the server as a container on the router, reach it as "
                   f"<b>https://{DOMAIN}</b>, and connect it to your hotspot routers.",
                   ParagraphStyle("c3", parent=body, fontSize=11, leading=16, alignment=TA_CENTER)))
S.append(Spacer(1, 50 * mm))
S.append(Paragraph("Developed by SuuLink - suulink.com<br/>Guide version 1.2 - December 2026",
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
    ["Customer (hotspot) network", "<font face='Courier'>10.5.50.1/22</font> on bridge-hotspot = subnet "
     "<font face='Courier'>10.5.48.0/22</font>", ""],
    ["Customer Wi-Fi name", "<font face='Courier'>MyHotspot</font>", ""],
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

# ================= START HERE: step-by-step plan =================
def step(n, title, minutes):
    S.append(CondPageBreak(60 * mm))
    P(f"Step {n}. {title} <font size='9' color='#6b7785'>({minutes})</font>", h2)


def check(txt):
    box("Check before you continue", txt, bg=colors.HexColor("#eaf7ee"), bd=colors.HexColor("#2e9e5b"))


S.append(PageBreak())
P("START HERE - hAP ax3 + USB drive + Cloudflare Tunnel", ParagraphStyle("sh", parent=h1, textColor=ACCENT))
P("Follow these 12 steps in order. Together they are the complete setup for a <b>hAP ax3</b> with a USB drive and a "
  "Cloudflare Tunnel, so you don't need a public IP or any open ports. Each step ends with a check: don't go on until "
  "it passes. Type the commands in Winbox under <b>New Terminal</b>. The later sections are reference for other setups.")
table([
    ["You need", "Details"],
    ["hAP ax3", "RouterOS 7, internet working on ether1, LAN address 192.168.88.1 (the default)"],
    ["USB 3 drive", "16 GB or more. A small USB SSD lasts longer than a flash stick. <b>It will be erased.</b>"],
    ["Windows PC", "Connected to <b>ether2</b> by cable, with Winbox. Stay on ether2: step 10 moves the other ports"],
    ["Accounts", "Hostinger (your domain), Cloudflare (free), GitHub (this project)"],
], [35, 135])
box("Which domain moves to Cloudflare?",
    f"The tunnel needs the DNS of the whole domain at Cloudflare. For <b>{DOMAIN}</b> that is <b>suulink.com</b>: the "
    "website and mailboxes stay where they are, only the DNS moves. To leave suulink.com alone, use a separate "
    f"domain just for WiFi, and type its name wherever this guide says {DOMAIN}.", WARN_BG, WARN_BD)

step(1, "Update the router and install the container package", "20 min")
code("""
/system/backup/save name=before-container
/export file=before-container
/system/package/update/set channel=stable
/system/package/update/check-for-updates
/system/package/update/install
""")
B(["Download both backup files from Winbox <b>Files</b> to your PC before the update. The router reboots by itself.",
   "On mikrotik.com/download get <b>Extra packages</b> for <b>ARM64</b>, in the <b>same version</b> the router now "
   "runs. Unzip it, drag the <font face='Courier'>container-...-arm64.npk</font> file into <b>Files</b>, then run "
   "<font face='Courier'>/system/reboot</font>."])
check("<font face='Courier'>/system/package/print</font> lists <b>routeros</b> and <b>container</b> with the same "
      "version number.")

step(2, "Allow containers and the hotspot", "5 min")
code("/system/device-mode/update mode=advanced container=yes")
P("Type both settings in one command. Setting the mode resets every feature you leave out, so "
  "<font face='Courier'>mode=advanced</font> alone would switch containers off again.")
P("Within <b>5 minutes</b>, press the <b>reset or mode button</b> once, briefly, or unplug the power and plug it back "
  "in. Don't hold the reset button while the router starts: that can erase the configuration. A normal reboot cancels "
  "the change.")
check("<font face='Courier'>/system/device-mode/print</font> shows <b>container: yes</b> and "
      "<b>hotspot: yes</b>.")

step(3, "Prepare the USB drive", "5 min")
P("Plug it in and find its name. This guide uses <b>usb1</b>; if yours differs, change it in every command. "
  "Check the name twice, because formatting erases that disk.")
code("""
/disk/print
/disk/format usb1 file-system=ext4 label=suulink
""")
check("<font face='Courier'>/disk/print</font> shows usb1 with file system <b>ext4</b>. Never unplug it while the app "
      "runs: stop the containers and use <font face='Courier'>/disk/eject usb1</font> first.")

step(4, "Create the container network", "5 min")
code("""
/interface/bridge/add name=containers
/ip/address/add address=172.17.0.1/24 interface=containers
/interface/veth/add name=veth-app address=172.17.0.2/24 gateway=172.17.0.1
/interface/veth/add name=veth-cf  address=172.17.0.4/24 gateway=172.17.0.1
/interface/bridge/port/add bridge=containers interface=veth-app
/interface/bridge/port/add bridge=containers interface=veth-cf
/interface/list/member/add list=LAN interface=containers
/ip/firewall/nat/add chain=srcnat src-address=172.17.0.0/24 action=masquerade \\
    comment="containers to internet"
""")
check("<font face='Courier'>/interface/veth/print</font> lists veth-app and veth-cf. It is normal that they are not "
      "running yet.")

step(5, "Build the app image on GitHub", "15 min")
P("GitHub builds the image for the hAP ax3, so your PC doesn't need Docker. The build is defined in "
  "<font face='Courier'>.github/workflows/image.yml</font>.")
B(["Commit and push the project, including the <font face='Courier'>.github</font> folder, to the "
   "<font face='Courier'>main</font> branch.",
   "On GitHub open the project's <b>Actions</b> tab and wait until <b>Container image</b> has a green tick. If it did "
   "not start, open it and choose <b>Run workflow</b>.",
   "Open your GitHub profile &gt; <b>Packages</b> &gt; <b>suulink-wifi</b> &gt; <b>Package settings</b> and set the "
   "visibility to <b>Public</b>, so the router can download it. The image contains only the program, not your data "
   "or passwords."])
check("The package page shows the tag <b>latest</b> with <b>linux/arm64</b>.")

step(6, "Install and start the app", "15 min")
P("First create a secret key in PowerShell on your PC. Keep a copy somewhere safe and <b>never change it</b>: it "
  "protects the router passwords saved in the app.")
code("-join ((48..57)+(65..90)+(97..122) | Get-Random -Count 62 | ForEach-Object {[char]$_})")
P("Then on the router, replace the two values in &lt; &gt; and run:")
code(f"""
/container/envs/add list=ENV_SUULINK key=MV_SECRET_KEY value="<your 62-character key>"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_PASSWORD value="<strong password>"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_USER value="superadmin"
/container/envs/add list=ENV_SUULINK key=MV_DATABASE_URL \\
    value="sqlite:////srv/data/meshvoucher.db"
/container/envs/add list=ENV_SUULINK key=MV_ROUTER_DRIVER value="live"
/container/envs/add list=ENV_SUULINK key=MV_TRUSTED_PROXIES value="172.17.0.4"
/container/envs/add list=ENV_SUULINK key=MV_UPLOAD_DIR value="/srv/data/uploads"
/container/envs/add list=ENV_SUULINK key=MV_BACKUP_DIR value="/srv/data/backups"
/container/mounts/add list=MOUNT_SUULINK src=usb1/suulink/data dst=/srv/data

/container/config/set registry-url=https://ghcr.io tmpdir=usb1/pull
/container/add remote-image={IMAGE} interface=veth-app \\
    root-dir=usb1/containers/suulink envlists=ENV_SUULINK \\
    mountlists=MOUNT_SUULINK dns=1.1.1.1 name=suulink \\
    start-on-boot=yes logging=yes
""")
P("Run <font face='Courier'>/container/print</font> until the download has finished and the status is <b>stopped</b> "
  "(a few minutes), then start it:")
code("/container/start suulink")
check("From a PC on the LAN, <font face='Courier'>http://172.17.0.2:8000/admin</font> opens and you can sign in as "
      "superadmin. If not, look in Winbox <b>Log</b>. For <i>Permission denied</i> on /srv/data, run "
      "<font face='Courier'>/container/stop suulink</font>, "
      "<font face='Courier'>/container/set suulink user=0:0</font>, and start it again.")

step(7, "Connect the app to the router", "10 min")
code("""
/ip/service/set api address=172.17.0.2/32
/ip/service/enable api
/user/group/add name=mv policy=read,write,api,test,policy,sensitive
/user/add name=meshvoucher group=mv password="<another strong password>" \\
    address=172.17.0.2/32
""")
B(["<b>Moving from the app on your PC?</b> Do this first. In the old panel, <b>Settings &gt; Backup</b>: download a "
   "backup and <b>set a backup password</b>, because the new secret key is different. Restore it in the new panel with "
   "the same password, then sign in with your <b>old</b> panel login. Edit the router with the values below.",
   "In the panel open <b>Sites &amp; Routers</b> and add a site. Set <b>Hotspot LAN subnet</b> to "
   "<font face='Courier'>10.5.48.0/22</font>, the customer network you build in step 10.",
   "Add a router: role <b>Gateway</b>, host <font face='Courier'>172.17.0.1</font>, port "
   "<font face='Courier'>8728</font>, user <font face='Courier'>meshvoucher</font>."])
box("Already used Router Setup in the app on your PC?",
    "The router then has its hotspot and the meshvoucher user already. Don't run the last two commands above, and skip "
    "step 10 except its two walled-garden commands. Instead: restore your backup in the new panel, change the router's "
    "host to <font face='Courier'>172.17.0.1</font> in <b>Sites &amp; Routers</b>, then open <b>Router Setup</b>, "
    "choose the same site, enter router address <font face='Courier'>172.17.0.1</font>, the same Wi-Fi name and your "
    "admin password, and run it again. That gives the new panel its own login and keeps customers away from the "
    "container. Close the app on your PC afterwards: only one panel may manage the router.", WARN_BG, WARN_BD)
check("<b>Test connection</b> succeeds, and you have set a strong superadmin password (user menu &gt; <b>Change "
      "password</b>). Do this before the panel goes online in step 9.")

step(8, "Move the domain's DNS to Cloudflare", "30 min, then up to 24 hours")
B(["In Hostinger, open the DNS zone of <b>suulink.com</b> and take screenshots of <b>every</b> record.",
   "In Cloudflare: <b>Domains &gt; Onboard a domain</b>, enter <b>suulink.com</b>, choose the <b>Free</b> plan. "
   "Cloudflare scans your records but can miss some.",
   "Compare with your screenshots and add what is missing: the website (A / AAAA / CNAME, www, subdomains) and email "
   "(MX, SPF, DKIM, DMARC). Set mail records to <b>DNS only</b> (grey cloud).",
   "If <b>DNSSEC</b> is on in Hostinger, turn it off <b>first</b>. Changing nameservers while it is on can take the "
   "domain offline.",
   "In Hostinger, replace the domain's nameservers with the two that Cloudflare shows you."])
check("Cloudflare shows suulink.com as <b>Active</b> (it also emails you), the website still opens, and a test email "
      "arrives. To undo it, put the old Hostinger nameservers back.")

step(9, "Create the tunnel", "15 min")
B([f"In Cloudflare: <b>Networking &gt; Tunnels &gt; Create a tunnel</b>. Name it "
   "<font face='Courier'>suulink-wifi</font>.",
   "Cloudflare shows an install command. Don't run it. Copy only the <b>token</b>: the long text that starts with "
   "<font face='Courier'>eyJ</font>. Treat it like a password."])
P("On the router, paste the token and run:")
code("""
/container/envs/add list=ENV_CF key=TUNNEL_TOKEN value="<your token>"
/container/config/set registry-url=https://registry-1.docker.io
/container/add remote-image=cloudflare/cloudflared:latest interface=veth-cf \\
    root-dir=usb1/containers/cloudflared envlists=ENV_CF dns=1.1.1.1 \\
    cmd="tunnel --no-autoupdate run" name=cloudflared \\
    start-on-boot=yes logging=yes
""")
P("When <font face='Courier'>/container/print</font> shows it as stopped:")
code("/container/start cloudflared")
B(["Back in Cloudflare, open the tunnel &gt; <b>Routes &gt; Add route &gt; Published application</b>.",
   "Subdomain <font face='Courier'>wifi</font>, domain <font face='Courier'>suulink.com</font>, Service URL "
   "<font face='Courier'>http://172.17.0.2:8000</font>. Select <b>Add route</b>."])
check(f"The tunnel is <b>Healthy</b>, and <b>https://{DOMAIN}/admin</b> opens on a phone "
      "using mobile data.")

step(10, "Build the customer network and the hotspot", "30 min")
P("Customers get their own network, <b>bridge-hotspot</b>. Your PC on ether2 stays on the private one. Skip this part "
  "if the router already has a separate customer hotspot. Turn on <b>Safe Mode</b> in Winbox first, and replace "
  "the country with yours:")
code("""
/interface/bridge/add name=bridge-hotspot
/interface/bridge/port/set [find interface=ether3] bridge=bridge-hotspot horizon=1
/interface/bridge/port/set [find interface=ether4] bridge=bridge-hotspot horizon=1
/interface/bridge/port/set [find interface=ether5] bridge=bridge-hotspot horizon=1
/interface/bridge/port/set [find interface=wifi1] bridge=bridge-hotspot horizon=1
/interface/bridge/port/set [find interface=wifi2] bridge=bridge-hotspot horizon=1
/interface/wifi/set wifi1,wifi2 configuration.mode=ap configuration.ssid=MyHotspot \\
    configuration.country="<your country>" security.authentication-types="" \\
    datapath.client-isolation=yes disabled=no
/interface/wifi/set wifi1 channel.frequency=5180
/ip/firewall/filter/add chain=forward in-interface=bridge-hotspot \\
    out-interface-list=LAN action=drop comment="Customers: no private network"
/ip/firewall/filter/disable [find action=fasttrack-connection]
""")
B(["Ports with the same <b>horizon</b> can't talk to each other, which keeps customers apart.",
   "Use a 5 GHz channel that is legal in your country. 5180 is only an example.",
   "The drop rule protects your private network and the app's container. Don't add bridge-hotspot to the <b>LAN</b> "
   "list.",
   "<b>FastTrack must be off</b>, because plan speed limits don't apply to FastTracked traffic."])
P("Then run the wizard in Winbox: <b>IP &gt; Hotspot &gt; Servers &gt; Hotspot Setup</b>.")
table([
    ["Wizard screen", "Enter"],
    ["Hotspot Interface", "<font face='Courier'>bridge-hotspot</font>"],
    ["Local Address of Network", "<font face='Courier'>10.5.50.1/22</font> (room for about 1,000 devices)"],
    ["Masquerade Network", "Ticked"],
    ["Address Pool of Network", "Accept the suggestion"],
    ["Select Certificate", "<font face='Courier'>none</font>"],
    ["IP Address of SMTP Server", "<font face='Courier'>0.0.0.0</font>"],
    ["DNS Servers", "<font face='Courier'>1.1.1.1</font> and <font face='Courier'>8.8.8.8</font>"],
    ["DNS Name", f"<font face='Courier'>login.myhotspot.lan</font>. <b>Never {DOMAIN}</b>: that name must keep "
     "pointing to Cloudflare"],
    ["Name of Local Hotspot User", "Your own name and a strong password"],
], [60, 110])
P("Finally set the login methods and let customers open the portal before they log in:")
code(f"""
/ip/hotspot/profile/set hsprof1 login-by=cookie,http-chap,mac-cookie
/ip/hotspot/walled-garden/add dst-host={DOMAIN} comment="SuuLink portal"
/ip/hotspot/walled-garden/ip/add dst-host={DOMAIN} action=accept \\
    comment="SuuLink portal"
""")
box("No User Manager, no RADIUS",
    "The app creates the vouchers and speed limits on the router itself. Don't install MikroTik's User Manager, and "
    "leave <b>Use RADIUS</b> off.")
check(f"On a phone joined to the hotspot but <b>not</b> logged in, https://{DOMAIN}/admin/login opens.")

step(11, "Publish your portal page", "15 min")
B([f"Panel &gt; <b>Settings &gt; Portal</b>: set <b>Public URL of this server</b> to "
   f"<font face='Courier'>https://{DOMAIN}</font>.",
   "Leave <b>Announce Captive Portal API</b> off in the site settings. It cannot tell phones apart through a tunnel.",
   "<b>Portal Designer</b>: add your logo, colours and texts, then download <b>Router files</b> in <b>hosted</b> "
   "mode. The login page then lives on the router, so customers can still log in when the internet or Cloudflare "
   "is down.",
   "Unzip, and drag the files into the hotspot folder in Winbox <b>Files</b>, replacing the old ones. The folder is "
   "<font face='Courier'>hotspot</font>, or <font face='Courier'>flash/hotspot</font> on some routers. Keep md5.js. "
   "Upload the <font face='Courier'>img</font> folder too if there is one.",
   "Set the public URL <b>before</b> you download. After any design change, download and upload again."])
check("A phone that joins the hotspot sees your design, and the plans and balance checker load.")

step(12, "Test like a customer", "10 min")
B(["<b>Plans</b>: create a small test plan. <b>Vouchers</b>: generate one voucher.",
   "Log in with it on a phone. Within about a minute it shows under <b>Live Sessions</b>.",
   "Disconnect it from the panel and confirm the phone goes offline.",
   "Run a speed test and compare it with the plan. If it is faster, FastTrack is still on (step 10).",
   "On the customer Wi-Fi, <font face='Courier'>192.168.88.1</font> and "
   "<font face='Courier'>http://172.17.0.2:8000</font> must <b>not</b> open.",
   "Unplug the router for 10 seconds. Both containers must start again by themselves.",
   "<b>Settings &gt; Backup</b>: download a backup and keep it on your PC with the secret key."])
table([
    ["Your address", "Use"],
    [f"https://{DOMAIN}/admin", "Admin panel"],
    [f"https://{DOMAIN}/m/", "Mobile app"],
    [f"https://{DOMAIN}/portal/&lt;site-slug&gt;", "Customer portal in a browser"],
], [90, 80])
S.append(CondPageBreak(90 * mm))
P("Optional: add more access points (nodes)", h2)
P("Each node is a plain bridge to the main router, so one voucher works everywhere. The full Winbox steps are in the "
  "panel under <b>User Guide</b>, step F. In short:")
B(["Reset the node with <b>No Default Configuration</b>. Put ether1-5, wifi1 and wifi2 in one bridge named "
   "<font face='Courier'>bridge1</font>, with a DHCP client on it. Never run a hotspot or DHCP server on a node.",
   "<b>Cable:</b> use the same Wi-Fi settings as step 10 with a different 5 GHz channel, and connect the node's ether1 to "
   "ether3, 4 or 5 of the main router.",
   "<b>Wireless:</b> use a hidden 5 GHz link network and <font face='Courier'>station-bridge</font>, one hop only, with "
   "Wi-Fi 6 units at both ends. Never use cable and wireless on the same node: that creates a loop.",
   "On the main router, make the node's DHCP lease <b>static</b>. In the panel, add a <b>Device Policy</b> with "
   "action <b>Allow</b> for its MAC address.",
   "To monitor it, create the <font face='Courier'>meshvoucher</font> user on the node without an address limit, and "
   "allow its <font face='Courier'>api</font> service from <font face='Courier'>10.5.50.1/32</font> (the main router "
   "hides the container's address). Then add it in <b>Sites &amp; Routers</b> with role <b>Mesh node</b>."])
box("Updating the app later",
    "Push your changes and wait for the green tick on GitHub. Then run <font face='Courier'>/container/stop "
    "suulink</font> and, once it has stopped, <font face='Courier'>/container/remove suulink</font>. Set the registry "
    "to ghcr.io and repeat the <font face='Courier'>/container/add</font> command from step 6, then start it. Your "
    "data stays on the USB drive. Download a backup first.")
S.append(PageBreak())

# ================= 1. CAN YOUR ROUTER HOST IT =================
P("1. Read this first: can your router host the server?", h1)
P("RouterOS 7 can run Linux containers (the <b>container</b> package, RouterOS 7.4 and later). MikroTik supports "
  "containers only on <b>arm, arm64 and x86</b> CPUs, and recommends a fast external disk (USB 3 / NVMe). "
  "SuuLink Voucher Wifi is a Python (FastAPI) server, so it needs an arm64 or x86 router with about 1 GB RAM.")
table([
    ["Router", "CPU", "RAM", "Can host the server?"],
    ["<b>hEX RB750Gr3 (ROS 6.47)</b>", "MMIPS", "256 MB",
     "<b>No.</b> Can be upgraded to ROS 7 but has no container support. Use Path B or C."],
    ["hEX S RB760iGS", "MMIPS", "256 MB", "No"],
    ["hEX refresh E50UG", "ARM (EN7562CT)", "512 MB",
     "Not practical: MikroTik allows only arm32v5 images on this CPU"],
    ["RB5009UG+S+IN", "ARM64", "1 GB", "<b>Yes - recommended</b> (USB 3.0 for the disk)"],
    ["<b>hAP ax3</b>", "ARM64", "1 GB", "<b>Yes</b> (USB 3.0) - follow START HERE"],
    ["CCR2004 / CCR2116 / CCR2216", "ARM64", "4-16 GB", "Yes (use a USB or NVMe disk)"],
    ["CHR on a PC, mini PC or VPS", "x86-64", "any", "Yes (build the image for amd64)"],
], [55, 27, 18, 70])
S.append(CondPageBreak(45 * mm)); P("Choose your path:", h2)
table([
    ["Path", "When to use it", "Pages"],
    ["<b>hAP ax3 + USB + Cloudflare</b>", "Everything runs on the hAP ax3 and no public IP is needed.",
     "START HERE (12 steps)"],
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
code("/system/device-mode/update mode=advanced container=yes")
P("Within 5 minutes, press the router's <b>reset or mode button</b> briefly (or power-cycle a CHR / x86). "
  "Check with <font face='Courier'>/system/device-mode/print</font>: it must say <b>container: yes</b> and "
  "<b>hotspot: yes</b>.")

# ================= 4. disk + network =================
P("4. Prepare the disk and the container network", h1)
P("Plug a USB 3 drive (16 GB or more, it will be erased) into the router and format it as ext4:")
code("""
/disk/print
/disk/format usb1 file-system=ext4 label=suulink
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
/ip/firewall/nat/add chain=srcnat src-address=172.17.0.0/24 action=masquerade \\
    comment="containers to internet"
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
/container/envs/add list=ENV_SUULINK key=MV_DATABASE_URL \\
    value="sqlite:////srv/data/meshvoucher.db"
/container/envs/add list=ENV_SUULINK key=MV_ROUTER_DRIVER value="live"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_USER value="superadmin"
/container/envs/add list=ENV_SUULINK key=MV_SUPERADMIN_PASSWORD value="<strong password>"
/container/envs/add list=ENV_SUULINK key=MV_TRUSTED_PROXIES value="172.17.0.3"
/container/envs/add list=ENV_SUULINK key=MV_UPLOAD_DIR value="/srv/data/uploads"
/container/envs/add list=ENV_SUULINK key=MV_BACKUP_DIR value="/srv/data/backups"
/container/mounts/add list=MOUNT_SUULINK src=usb1/suulink/data dst=/srv/data

/container/add file=usb1/suulink-wifi-arm64.tar interface=veth-app \\
    root-dir=usb1/containers/suulink envlists=ENV_SUULINK mountlists=MOUNT_SUULINK \\
    name=suulink start-on-boot=yes logging=yes
/container/print          (wait until status=stopped: the image is extracted)
/container/start suulink
""")
B(["<b>Older RouterOS 7 builds</b> use other option names (for example "
   "<font face='Courier'>envlist=</font>). These commands match the RouterOS 7.26 manual: upgrade to the latest "
   "stable if one is refused.",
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
P("No hotspot yet? Build the customer network as in <b>START HERE, step 10</b> (on a router without Wi-Fi, leave out "
  "the wifi lines), but in the drop rule write <font face='Courier'>out-interface=bridge</font> instead of "
  "<font face='Courier'>out-interface-list=LAN</font>, because here customers must reach the Caddy container.")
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
   "<b>Sites &amp; Routers</b>: add site <i>GW-Main</i> with <b>Hotspot LAN subnet</b> set to your customer network "
   "(<font face='Courier'>10.5.48.0/22</font> for a router address of 10.5.50.1/22), then a router of role <b>Gateway</b>, host "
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
    ["Limit RAM (optional)", "<font face='Courier'>/container/config/set memory-high=512M</font> keeps the router "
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
   "If a firewall rule blocks the hotspot from your private network, add an accept rule for "
   "<font face='Courier'>192.168.88.10</font>, TCP ports 80 and 443, above it.",
   "Keep the server off the hotspot network (on a LAN port that is not a hotspot interface), "
   "or add it to <font face='Courier'>/ip hotspot ip-binding</font> as <i>bypassed</i>."])

# ================= 12. PATH C =================
P("PATH C - No public IP: Cloudflare Tunnel", ParagraphStyle("pc", parent=h1, textColor=ACCENT))
P("12. Publish the server without opening any port", h1)
P("The tunnel makes an outgoing connection to Cloudflare, so it works behind CGNAT. Your domain's DNS must be "
  "managed by Cloudflare (free plan).")
B(["Cloudflare dashboard &gt; <b>Networking &gt; Tunnels</b> &gt; create a tunnel and copy its "
   "<b>token</b>.",
   f"<b>Routes &gt; Add route &gt; Published application</b>: <font face='Courier'>{DOMAIN}</font> -&gt; service "
   "<font face='Courier'>http://172.17.0.2:8000</font> (Path A) or "
   "<font face='Courier'>http://localhost:8000</font> (Path B server).",
   "Skip Caddy and the 80/443 dst-nat: Cloudflare provides HTTPS."])
P("On an arm64/x86 RouterOS 7 router, next to the SuuLink container:", h2)
code("""
/interface/veth/add name=veth-cf address=172.17.0.4/24 gateway=172.17.0.1
/interface/bridge/port/add bridge=containers interface=veth-cf
/container/add remote-image=cloudflare/cloudflared:latest interface=veth-cf \\
    root-dir=usb1/containers/cloudflared dns=1.1.1.1 \\
    name=cloudflared start-on-boot=yes logging=yes \\
    cmd="tunnel --no-autoupdate run --token <YOUR-TUNNEL-TOKEN>"
/container/start cloudflared
""")
P("Hotspot and LAN with a tunnel: there is no Caddy, so <b>replace section 8's DNS and walled-garden lines</b>. "
  "Don't add the static DNS entry (the certificate lives at Cloudflare, so clients must go through it), and let "
  "hotspot users reach the domain before login by name:", h2)
code(f"""
/ip/hotspot/walled-garden/add dst-host={DOMAIN} comment="SuuLink portal"
/ip/hotspot/walled-garden/ip/add dst-host={DOMAIN} action=accept \\
    comment="SuuLink portal"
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
    ["Hotspot shows <i>not allowed by device-mode</i>, or containers stopped working after a mode change",
     "Run <font face='Courier'>/system/device-mode/update mode=advanced container=yes</font> and confirm it with a "
     "power cycle (START HERE step 2)."],
    ["Speed limits are ignored", "FastTrack is still on. Disable it in <b>IP &gt; Firewall</b> (START HERE step 10)."],
    ["Phones on a node get a 192.168.88.x address", "The node still runs its default setup. Reset it with <b>No Default "
     "Configuration</b>."],
    ["The whole network freezes after adding a node", "Its cable and wireless link are both active. Keep only one."],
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
    "Router is arm64/x86 on RouterOS 7, container package installed, device-mode container: yes and hotspot: yes (Path A)",
    "Customers are on their own network, FastTrack is off, and a customer phone can't open 192.168.88.1",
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
