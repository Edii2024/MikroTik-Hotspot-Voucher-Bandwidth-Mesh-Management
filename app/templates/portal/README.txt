SuuLink Voucher Wifi hotspot files for site "{{ site.name }}" ({{ mode }} mode)
=====================================================================
First time? Set up the router with the panel's User Guide, steps A to H (/admin/guide). These files are step G.
{% if mode == 'external' %}
1. Upload login.html to the router's hotspot folder (Winbox > Files > hotspot/), replacing the existing file.
2. Login methods:  /ip hotspot profile set [find] login-by=https,http-pap,cookie,mac-cookie
   (PAP sends the voucher code as typed - only acceptable over HTTPS, see step 5.)
3. Walled garden:  /ip hotspot walled-garden ip add dst-address=<THIS-SERVER-IP> action=accept
                   /ip hotspot walled-garden add dst-host=<your-portal-domain> action=allow
   If this server is on the router's private network, guests also need a firewall accept rule to it
   above the "bridge-hotspot to bridge" drop rule (User Guide, step E).
4. Set "Public URL" in System Settings to an https:// address.
{% else %}
1. Upload login.html, status.html and alogin.html to the router's hotspot folder
   (Winbox > Files > hotspot/), replacing the existing files. Keep md5.js in place.
   If this zip has an img/ folder (uploaded logo/background), upload its files to hotspot/img/ too.
2. Login methods:  /ip hotspot profile set [find] login-by=https,http-chap,cookie,mac-cookie
3. Optional: to enable the in-portal balance checker and terms-acceptance records, set "Public URL"
   in System Settings, re-download these files, and add the server to the walled garden
   and firewall (User Guide, step E).
{% endif %}
5. HTTPS for the login itself (recommended - otherwise codes cross the WiFi unencrypted):
   - Give the hotspot a DNS name with a real certificate, e.g. wifi.example.com
     (Let's Encrypt via /certificate enable-ssl-certificate on RouterOS 7, or import one).
       /ip hotspot profile set [find] dns-name=wifi.example.com ssl-certificate=<cert-name>
   - In Sites & Routers, set "Router login URL" to https://wifi.example.com/login
6. Captive Portal API (RFC 8908) + DHCP option 114 (RFC 8910) - modern phones show the portal and the
   time left without HTTP interception. Turn it on per site in Sites & Routers. The server pushes it.
{%- if capport_url %}
   API address for this site: {{ capport_url }}
{%- endif %}

Re-download and re-upload after changing the portal design.
