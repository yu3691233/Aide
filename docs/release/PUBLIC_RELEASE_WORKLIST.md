# Public release worklist

## Ready for owner approval

- [x] Add the project's Apache-2.0 license; keep bundled third-party notices separately.
- [ ] Review and publish the privacy notice.
- [ ] Add a public security/privacy contact address.

## Engineering work in progress

- [x] Remove hidden VBS startup from the installer.
- [x] Make first launch and login startup user-initiated.
- [x] Remove DevSpace from the AideLink product.
- [ ] Resolve known server test failures before the first public release.
- [x] Implement upload authentication, ownership checks, and explicit preview/delete cleanup; validate with the current security regression.
- [ ] Review the remaining command-launch path for untrusted input.

## Release verification

- [ ] Build from a clean checkout.
- [ ] Install on a clean Windows user profile.
- [ ] Verify manual launch, tray visibility, uninstall, and no unintended startup entry.
- [ ] Scan the installer and submit any 360-only detection as a false positive.
- [ ] Publish source revision and installer checksum with the release.

Current implementation scope and release gates: [PUBLIC_RELEASE_PLAN.md](PUBLIC_RELEASE_PLAN.md). The old local installation result is not proof for the modified installer.
