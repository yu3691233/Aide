# AideLink privacy notice (draft)

> This is a publication draft. The project owner must review and approve it before release.

## Local-first operation

AideLink runs a local bridge on the user's computer and connects it to the user's Android device and selected desktop tools. Normal operation keeps bridge state, device settings, logs, screenshots, project paths, and configured credentials on the user's own devices.

## Information processed locally

- Connection settings, device aliases, and selected project paths.
- Messages, screenshots, clipboard content, and task data that the user chooses to send through AideLink.
- Optional API credentials entered by the user for third-party AI providers.

## Network connections initiated by the user

AideLink may connect to a device on the local network, a user-configured desktop IDE, or an AI provider selected and configured by the user. Optional features may access a user-configured update source, remote bridge URL, or tunnel service. AideLink does not include analytics, advertising, or an account service operated by the project.

## User controls

Users can leave automatic startup disabled, choose whether to enable network or tunnel features, approve or revoke paired devices, and revoke credentials from the relevant third-party provider. The Windows installer keeps user data by default on uninstall. Explicitly choosing to clear data also removes attachments and task working copies in the managed data directory; configured external project folders remain untouched. Browser drafts and offline tasks are stored in that browser and must be removed there separately.

## Security note

The local bridge can control configured development tools and interact with connected devices. New configurations listen on loopback by default; enabling LAN access still requires each remote device to be approved on the computer. Pairing does not encrypt HTTP traffic. Users should use a trusted private network or HTTPS for remote access and should not expose the management service directly to the internet.

## Contact

See the repository's SECURITY.md for the private reporting process. The maintainer must verify and enable the reporting channel before the first public release.
