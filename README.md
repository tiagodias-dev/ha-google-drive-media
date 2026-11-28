# Google Drive Media

Custom integration for Home Assistant that adds **Google Drive** as a source in the Media browser. You can browse the folders you choose and open images, videos, audio and previews of PDFs and documents.

Access is read-only (`drive.readonly`). Files are proxied through Home Assistant with authentication, so the browser never receives Google tokens.

## Requirements

- Home Assistant 2025.6 or newer
- A Google Cloud project with the **Google Drive API** enabled
- An OAuth client ID of type **Web application**, with redirect URI `https://my.home-assistant.io/redirect/oauth`

## Install

1. Add this repository as a custom repository (category *Integration*) in the Marketplace / HACS, and install it.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Google Drive Media**, enter the OAuth client ID and secret, and authorize your Google account.

## Choose folders

Open **Configure** on the integration and add one folder per line:

```
Invoices | https://drive.google.com/drive/folders/<folder-id>
https://drive.google.com/drive/folders/<another-folder-id>
```

A line with only a link uses the folder's own name. If you leave the list empty, the browser shows the whole *My Drive*.

## Hide other media sources

Under **Configure** you can also pick media sources to hide from the root of the Media browser (for example *Camera* or *Text-to-speech*). They are only hidden from that list: they keep working for media players, notifications and dashboards.

## Behaviour

| File type | In the Media browser |
|---|---|
| Folders | Browsable |
| Images, video, audio | Played or shown directly (video supports seeking) |
| PDF, Docs, Sheets and other files with a Drive thumbnail | Shown as a large preview image of the first page |
| Files without a thumbnail | Listed, not openable |

## License

MIT
