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

Users can leave automatic startup disabled, choose whether to enable network or tunnel features, remove local state by uninstalling or deleting the AideLink data directory, and revoke credentials from the relevant third-party provider.

## Security note

The local bridge can control configured development tools and interact with connected devices. Users should not expose it to an untrusted network and should configure a password whenever LAN access is enabled.

## Contact

Security and privacy contact: security@aide6.com.
