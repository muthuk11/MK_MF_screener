# ESP32 NAS implementation example

Source: <https://github.com/akashdip2001/NAS-with-ESP32>

Reviewed commit: `bb7a913a3c37f74e58f6e4d3ca4e4cba0e3046e2` on the `main` branch. Files reviewed: `README.md`, `NAS_32_connect_with_access_point.ino`, `NAS_32_create_access_point.ino`, `NAS_32_with_Authentication.ino`, and `index.html`.

## Scope

Use this repository as a community implementation example for an ESP-WROOM-32 browser-accessible SD-card file server. It demonstrates Wi-Fi station and soft-AP modes, SD over SPI, asynchronous HTTP routes, multipart uploads, downloads, deletion, file listing, and a mobile-friendly browser page.

It is not an authoritative Espressif reference, a supported `ESP32-CodeGen-Agent` template, or evidence that the code was compiled or hardware-tested in this workspace. The repository declares no license, so learn from its architecture and behavior but do not copy substantial source into generated projects without confirmed reuse permission.

## Reusable architecture

- Initialize the exact board's SD/SPI bus and verify card mount before starting file routes.
- Choose station mode for an existing trusted network or soft-AP mode for direct local access. Report the assigned IP over serial.
- Keep storage operations behind explicit routes: list, download, upload, and delete.
- Stream uploads in bounded chunks to storage rather than buffering complete files in RAM.
- Serve the browser UI from SD or firmware storage and keep API responses machine-readable where practical.
- Use attachment response headers for downloads when the browser should preserve the filename.
- Emit serial diagnostics for Wi-Fi state, SD mount failures, upload progress, and storage errors.

## Corrections required before reuse

1. Never embed real Wi-Fi, AP, or administrator credentials in source. Use ignored local configuration, provisioning, or a secret store. Replace the credentials exposed in the example.
2. Require authentication and authorization for upload, overwrite, rename, and delete. Basic authentication over plain HTTP does not protect credentials from network observers; keep the device on a trusted isolated network or use an authenticated gateway/VPN with transport security.
3. Use `POST` or `DELETE` for destructive operations and add CSRF protection where a browser holds credentials. Do not delete files through an unauthenticated `GET` request.
4. Canonicalize and allowlist filenames. Reject `..`, path separators, control characters, hidden/internal paths, overlong names, and paths outside the configured storage root. HTML-escape filenames before inserting them into a page and URL-encode query/path values.
5. Enforce upload size, available-space, extension/content, request-rate, and timeout limits. Write to a temporary file and atomically rename after a successful upload when the filesystem permits it; remove partial files after failure.
6. Do not use one global `File` object for concurrent asynchronous uploads. Associate upload state with the request or serialize uploads explicitly.
7. Send exactly one final HTTP response. The example's upload route and upload callback can both respond to the same request.
8. Check every `open`, `write`, `close`, `remove`, directory iteration, and response result. Return explicit 400, 401/403, 404, 409, 413, 507, and 500-class errors as appropriate.
9. Avoid building an unbounded file list in one Arduino `String`; paginate or stream directory entries to reduce heap fragmentation and memory pressure.
10. Close directory and file handles consistently. Protect SD access if callbacks can operate concurrently.
11. Configure the SPI bus explicitly when non-default pins are intended. Defining SCK/MOSI/MISO constants alone does not configure them. Confirm CS, bus, pull-ups, card voltage, wiring length, and pin conflicts against the exact board schematic.
12. Add bounded Wi-Fi connection retries, reconnect behavior, watchdog-safe scheduling, storage health checks, and recovery after card removal or write failure.
13. Pin maintained, framework-compatible versions of the async web server and TCP dependency. Verify their current ownership, APIs, and Arduino-ESP32 compatibility rather than following stale library URLs.

## Validation plan for a derived project

- Compile with the selected board FQBN and pinned Arduino-ESP32/library versions.
- Verify boot with no card, invalid card, full card, read-only/failing card, and card removal.
- Test zero-byte, large, duplicate-name, interrupted, simultaneous, and malicious-filename uploads.
- Confirm unauthorized clients cannot list private files or perform any write/delete operation.
- Measure heap, task watchdog behavior, transfer throughput, and Wi-Fi stability during repeated uploads and downloads.
- Power-cycle during a write and verify that existing files and the directory remain recoverable.
- Run the service only on the intended trusted network and verify that it is not exposed by router port forwarding or an unauthenticated public tunnel.

## Product boundary

An ESP32 SD file server is suitable for small, local, low-concurrency transfers and embedded logging. Do not describe it as a replacement for a fault-tolerant multi-user NAS. It lacks the RAM, storage integrity features, throughput, access controls, backup model, and update/security lifecycle expected from conventional NAS products unless those capabilities are supplied by additional infrastructure.
