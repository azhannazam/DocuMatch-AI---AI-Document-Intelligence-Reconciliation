# Using DocuMatch AI from a phone

The app runs on the laptop. A phone on the same Wi-Fi opens it in its browser, like a website. Only the web page (port
3000) is opened to the network; the backend and Ollama stay reachable from the laptop alone.

## Before you start

- **Create the first admin account on the laptop first**, at <http://localhost:3000>, before opening the app to the
  network. Until that account exists, anyone on the network could create it.
- Connect the phone and the laptop to the same Wi-Fi. Use a network you trust, such as your home network.

## Option 1: the native app (`scripts\dev.ps1`)

1. On the laptop, start the app for the local network:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 -Lan
   ```

   It prints the address to open, such as `http://192.168.1.100:3000`, and warns if Windows treats the network as
   public.

   On macOS or Linux, set `HOST=0.0.0.0` in `.env` and start the app with `make dev-backend` and `make dev-frontend`.
   Only the frontend reads `HOST`; the backend stays on `127.0.0.1`. Find the address as described in step 2 of
   option 2.
2. Open the printed address in the phone's browser. If it does not load, see [Firewall](#firewall).

## Option 2: Docker

This path has been checked on the computer only (the port opens on every network interface); it has not yet been
tried from a phone.

1. In `.env` in the repository folder, set:

   ```dotenv
   HOST=0.0.0.0
   ```

   Then apply it. Compose recreates the frontend container with the new address:

   ```
   docker compose up -d
   ```

   The default, `HOST=127.0.0.1`, publishes port 3000 on the laptop only.
2. Find the laptop's address on the Wi-Fi:

   | System | Command | Look for |
   |---|---|---|
   | Windows | `ipconfig` | "IPv4 Address" under the Wi-Fi adapter |
   | macOS | `ipconfig getifaddr en0` | The address it prints |
   | Linux | `hostname -I` | The first address, usually `192.168.x.x` or `10.x.x.x` |

   Ignore addresses of virtual adapters (Docker, WSL, Hyper-V, VPNs), such as `172.x.x.x` on Windows.
3. Open `http://<that address>:3000` on the phone, for example `http://192.168.1.100:3000`. If it does not load, see
   [Firewall](#firewall).

To close the app to the network again, set `HOST=127.0.0.1` and run `docker compose up -d` once more.

## Firewall

**Windows.** Try the address on the phone first: Windows may already allow the connection. If it does not load, allow
TCP port 3000 on private networks. In an **administrator** PowerShell, once:

```powershell
New-NetFirewallRule -DisplayName "DocuMatch AI (TCP 3000)" -Direction Inbound -Protocol TCP -LocalPort 3000 -Action Allow -Profile Private
```

The rule applies only to networks marked **Private**. If this is your home network, set it under
Settings → Network & internet → Wi-Fi → your network's properties → Private network.
Do not do this on public or shared Wi-Fi. The rule is for the port, so it covers both Node.js (option 1) and Docker
Desktop (option 2).


**macOS.** If the firewall is on, allow incoming connections for the program it asks about (Node.js or Docker) when
macOS prompts you.

**Linux.** With the native app, allow TCP 3000 from your local network in your firewall, for example
`sudo ufw allow from 192.168.1.0/24 to any port 3000 proto tcp`. With Docker, be aware that Docker writes its own
firewall rules for published ports, which `ufw` rules do not restrict: with `HOST=0.0.0.0` the port is open on every
network the laptop joins.

## If it does not load

- Windows may have created a *Block* rule for Node.js if you dismissed its firewall prompt. Block rules win
  over allow rules, so remove it in "Windows Defender Firewall with Advanced Security" → Inbound Rules.
- Guest and corporate Wi-Fi often stops devices from reaching each other ("client isolation"). Use a home network or
  the laptop's hotspot.
- The laptop's address can change. Look it up again (restart `dev.ps1`, or run the command from step 2 of option 2).
  A DHCP reservation in the router keeps it the same.
- Check that the page loads on the laptop at <http://localhost:3000> first.

## Limitations

- The laptop must stay switched on, with the app running.
- Both devices must be on the same network.
- The firewall must allow the connection: inbound TCP 3000, on private networks only.
- Processing happens on the laptop. The AI model does not run on the phone.
- This does not make the application publicly accessible over the internet, and it should not be: never forward the
  port from your router.
- Traffic is unencrypted HTTP. Anyone on the same network could read it, so use a trusted network only.
