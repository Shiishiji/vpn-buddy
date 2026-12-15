# VPN Buddy

An Omarchy bar widget for importing OpenVPN configs and managing NetworkManager
VPN profiles. Pick a credential source for each OpenVPN profile: NetworkManager,
KeePassXC, Secret Service or 1Password.

[llms.txt](llms.txt) is a short documentation index for AI assistants.

## Preview

![VPN Buddy in the Omarchy bar, showing one connected and one disconnected OpenVPN profile](preview.png)

<details>
<summary>Watch the 9-second demo</summary>

![VPN Buddy connects a VPN, shows its tunnel details, then tests network reachability](assets/demo.gif)

The demo uses sample profiles and simulated network test results.

</details>

## Install

```sh
omarchy plugin add https://github.com/Shiishiji/vpn-buddy.git --enable
```

Requires Omarchy 4.6 or later (tested on 4.6.1), Python 3, and a running
NetworkManager with `nmcli`. Network diagnostics use `ip` (`iproute2`) and
HTTPS tests use `curl`. For `.ovpn` import and OpenVPN, install
`networkmanager-openvpn`. Optional providers require `keepassxc` and `libsodium`,
`libsecret` (`secret-tool`), or the 1Password CLI (`op`), respectively. VPN Buddy
uses your desktop's existing NetworkManager permissions.

## Use

- Click the bar icon to open the VPN list. Connect or disconnect each profile
  individually. Other tunnels are left alone; which routes and DNS settings take
  precedence is determined by the profiles and NetworkManager.
- The dot beside each profile shows whether it is connected (green),
  disconnected (red), or connecting or disconnecting (amber). Its info button
  shows the configured OpenVPN endpoint and the active tunnel's interface,
  addresses, DNS, and routes.
- **Test network** shows which interfaces Linux chooses for public IPv4 and
  IPv6 and sends HTTPS HEAD requests to Cloudflare, Google, and Quad9 on demand.
  The Cloudflare probe uses a fixed IPv4 address to test connectivity without a
  DNS lookup. Results report reachability and elapsed time, not bandwidth.
- **Import .ovpn** creates a NetworkManager profile for the current user without
  connecting. Keep separately referenced certificates and keys at their
  original paths. If the file contains embedded keys or certificates, use a
  writable folder for the import; NetworkManager extracts those files under
  unique names. Import configs from sources you trust.
- **Credentials** sets the password source for an OpenVPN profile. The username
  is configured in the NetworkManager profile, or defaults to your Linux user.
  **Connect in terminal** uses `nmcli --ask` for manual entry, including prompts
  supported by your installed NetworkManager OpenVPN plugin.
- **Manage** lets you move profiles up or down. VPN Buddy remembers the order
  across restarts. **Delete** removes the selected profile from NetworkManager
  after confirmation. It leaves the original `.ovpn` file and any password
  manager entry in place.
- VPN Buddy also lists NetworkManager WireGuard and other NetworkManager VPN
  profiles. External password providers apply only to OpenVPN. OpenVPN 3,
  `openvpn-client@`, and `wg-quick` profiles outside NetworkManager aren't listed.

### External passwords

Set the username in your NetworkManager profile and set the password storage
mode to **Ask every time**. This ensures NetworkManager requests a password
instead of reusing a saved one. VPN Buddy sets that mode on newly imported
password-based profiles. For an existing profile, use its NetworkManager editor
or run the following with the profile UUID:

```sh
nmcli connection modify uuid UUID vpn.user-name 'my-vpn-user' +vpn.data 'password-flags=2'
```

If the profile already has an OpenVPN-specific username, update that field in
the editor; OpenVPN uses it ahead of the generic `vpn.user-name` property.

**KeePassXC:** Enable browser integration in KeePassXC and open your database.
Give the entry a unique URL (for example `https://work-vpn.example.invalid`)
and enter the same URL in VPN Buddy. The URL is a local lookup key; VPN Buddy
doesn't visit it. Click **Pair with KeePassXC**, approve the request in KeePassXC
and save the profile. Pairing is shared by the widget's profiles using that
database. The database must be unlocked when the password is requested.

**Secret Service:** Start a Secret Service provider, such as GNOME Keyring or
KeePassXC with Secret Service integration enabled. The Credentials panel shows
the profile UUID. Store the password from a terminal; `secret-tool` prompts
for it without adding it to your shell history:

```sh
secret-tool store --label='Work VPN' service vpn-buddy profile UUID
```

Use the same attributes for exactly one item. Keep the provider unlocked or
approve its unlock prompt when it appears.

**1Password:** Install `op`, sign in, and enable the 1Password desktop app's CLI
integration for use from the bar. Paste the secret reference to the password
field (for example `op://Work/Office VPN/password`). Approve any access prompt
in 1Password. A session configured only in a terminal won't be inherited by
the running shell.

VPN Buddy saves profile order, provider choices, references and KeePassXC pairing metadata in
`${XDG_STATE_HOME:-$HOME/.local/state}/vpn-buddy`. Retrieved passwords pass to
`nmcli` via an anonymous memory file, without being passed through QML, command
arguments, environment variables, or persistent plugin settings. The widget
listens for local `nmcli monitor` events to update its status.

## Remove

```sh
omarchy plugin remove io.github.shiishiji.vpn-buddy
```

Imported NetworkManager profiles remain available. Remove unwanted profiles in
NetworkManager by UUID. The `vpn-buddy` state directory can be removed separately;
revoke its pairing in the KeePassXC database or remove any Secret Service items
you created if you no longer want them.

## Development

```sh
omarchy plugin validate .
qmllint -I "$OMARCHY_PATH/shell" ./*.qml
python3 -B -m unittest discover -s tests
omarchy agent look plugin .
```

Inspired by [MultiVPN for Omarchy](https://github.com/Nepomuk-Software/MultiVPN),
particularly its per-tunnel controls and NetworkManager import.
