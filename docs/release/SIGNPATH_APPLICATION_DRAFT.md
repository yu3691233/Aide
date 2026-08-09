# SignPath Foundation application checklist

## Project information

- Project name: AideLink
- Source repository: **[add public GitHub repository URL]**
- Release page: **[add GitHub Releases URL]**
- Maintainer and approver: **[add GitHub organization or account]**

## Before applying

- [ ] Add an OSI-approved license to the repository.
- [ ] Confirm every distributed component is open source or a permitted system library.
- [ ] Publish a release build from the public repository.
- [ ] Link the public privacy notice: `docs/release/PRIVACY_DRAFT.md` after owner approval and rename.
- [ ] Publish a concise description of AideLink's local bridge, Android, and desktop IDE functions.
- [ ] Configure protected release branches and named approvers in GitHub.

## Signing scope

Sign the Windows release installer produced by the public build pipeline. The installer must not auto-start at installation or create hidden-script startup entries. Release notes should include the source revision and checksums.

## Owner action

The owner must submit the SignPath application and approve its GitHub integration. Do not submit this draft until the placeholders are completed and the privacy notice is approved.
