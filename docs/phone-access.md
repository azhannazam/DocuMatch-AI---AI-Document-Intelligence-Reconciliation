# Using DocuMatch AI from a phone

1. Connect the phone and the laptop to the same Wi-Fi.
2. On the laptop, start the app for the local network:

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\dev.ps1 -Lan
   ```

   It prints the address to open, such as `http://192.168.1.100:3000`.
3. Try the address on the phone first: Windows may already allow Node.js. If it does not load, allow the
   connection through Windows Firewall. In an **administrator** PowerShell, once:

   ```powershell
   New-NetFirewallRule -DisplayName "DocuMatch AI (TCP 3000)" -Direction Inbound -Protocol TCP -LocalPort 3000 -Action Allow -Profile Private
   ```

   The rule applies only to networks marked **Private**. If this is your home network, set it under
   Settings → Network & internet → Wi-Fi → your network's properties → Private network.
   Do not do this on public or shared Wi-Fi.
4. Open the printed address in the phone's browser again.

Create the first admin account on the laptop before using `-Lan`: until it exists, anyone on the network
could create it.

## If it does not load

- Windows may have created a *Block* rule for Node.js if you dismissed its firewall prompt. Block rules win
  over allow rules, so remove it in "Windows Defender Firewall with Advanced Security" → Inbound Rules.
- Guest and corporate Wi-Fi often stops devices from reaching each other. Use a home network or a hotspot.
- The laptop's address can change. Restart the script to see the current one.

## Limitations

- The laptop must stay switched on, and both devices must be on the same network.
- Processing happens on the laptop, not on the phone.
- Traffic is unencrypted HTTP. Use a trusted network only, and never forward the port to the internet.
- This does not make the application publicly accessible.
