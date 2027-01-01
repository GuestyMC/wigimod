# WigiDash USB protocol used by WigiMod

Device: G.SKILL WigiDash `28da:ef01` (update mode `28da:ef02`), vendor-specific interface (class `0xff`), one bulk OUT endpoint `0x01` with 512-byte packets, control endpoint 0.
Tested unit: `WigiDash-1.0_20241006_1755`, UID `1f0049000f51323531373132`.

This is the subset of the protocol the ElmorLabs `Linux_WigiDash_Package` (`wigi_linux`) uses in `EUsbIf`/`Wigidash_worker` and the community Linux drivers document, re-implemented directly over libusb. No vendor binary or source is linked. It is clean-room interoperable code driven by protocol facts.

## Transfers

- Class control OUT: `bmRequestType = 0x21`, `wIndex = 0`, `wValue` as below, little-endian payloads.
- Class control IN: `bmRequestType = 0xA1`, `wIndex = 0`.
- Bulk OUT: endpoint `0x01`.

| Request | Dir | Payload | Meaning |
|---|---|---|---|
| `0x00` | IN | 3 bytes | Mode: `"WD\0"` application, `"BL\0"` bootloader |
| `0x04` | IN | 64 bytes | Firmware string (ASCII, NUL-terminated) |
| `0x05` | IN | 13 bytes | MCU UID |
| `0x10` | IN | 48 bytes | Device config block (freeze/brightness/name/etc.) |
| `0x12` | OUT | — | Wake / clear sleep timeout |
| `0x33` | IN | 8 bytes | Touch + status report (see below) |
| `0x50` | IN | 1 byte | Brightness 0–100 |
| `0x51` | OUT | 1 byte | Set brightness (not persisted to flash) |
| `0x90` | OUT | — | Clear page; `wValue = page` |
| `0x91` | OUT | 20 bytes | Declare/reconfigure a page region; `wValue = (page << 8) | region` |
| `0x92` | OUT | — | Remove region; `wValue = (page << 8) | region` |
| `0x61` | OUT | 8 bytes | Region write setup: `u32 offset`, `u32 length`; `wValue = (page << 8) | region` |
| (bulk) | OUT `0x01` | `length` bytes | RGB565 little-endian pixels for the region write |
| `0x63` | OUT | — | Clear/complete/abort the pending region write |
| `0x70` | OUT | — | Show hardware page; `wValue = 0x20 | page | (transition << 2)` |

`0x91` region config (20 bytes): `x, y, width, height` as signed 16-bit LE, then base colour (`u16`), padding (`u16`), draw address (`u32`), flags (`4 x u8`) — WigiMod sends zeros for the latter fields.

`0x70` transitions: `0` wipe east, `1` wipe west, `2` wipe north, `3` wipe south, `4` none. WigiMod uses none for initial paint, north for opening a detail and south for going back; page forward/swipe-left uses transition `0`, page reverse/swipe-right uses `1`.

## Startup handshake (WigiMod)

1. Open `28da:ef01`, configuration 1. Claim interface 0 happens on the first transfer; libusb makes this exclusive per handle.
2. Read UID, mode (`WD`), firmware, config, brightness (exact query set/order of the ElmorLabs driver).
3. Send `0x12` wake; set brightness with `0x51`.
4. For each hardware page used: `0x90` clear, one `0x91` for region 0 covering the full 1016×592 active area, write initial region pixels with `0x61`+bulk, then `0x70` show.
5. Poll `0x33` every 8 ms on the same handle for touch. Hold-still > ~0.55 s produces a long-press event (customize mode).

No config block is written back to flash; brightness is applied in RAM only.

## Pages, regions and pixels

- Three hardware pages exist: `0`, `1`, `2`. WigiMod uses hardware page 0 for the leftmost dashboard page (Desktop mirror), page 1 for detail/browser views, and page 2 for the Start/World tile pages (reconfiguring page 2 when switching between later tile pages).
- The visible framebuffer is **1016×592** RGB565 inside the 1024×600 panel (4 px margins). WigiMod renders a 1024×600 logical canvas and crops the 4 px inset before conversion.
- **One region per hardware page.** Region 0 is configured once as the full 1016×592 active area. Overlapping/static+overlay region sets caused garbled bands on this unit, so WigiMod deliberately uses a single full-page framebuffer region and never overlays regions.
- A region write's `offset` is a byte offset inside that region's buffer; `length` bytes follow on the bulk endpoint. WigiMod writes changed row bands at `offset = top_row × 1016 × 2`; bands within 2 rows are merged. Equal frames write nothing.
- WigiMod never sends a full 1024×600 frame at runtime (the initial paint of a hardware page is the one full 1016×592 framebuffer write). The engine renders full frames at 60 fps internally; the backend sends changed row bands of the active page at ≤30 Hz.

## Measured link behaviour (this unit, USB 2.0 high speed)

- Full 1016×592 frame (1,202,944 bytes): **77–90 ms** in normal active operation (~13–15 MB/s). Initial/benchmark writes on an idle page were once measured at ~51 ms, but sustained active operation sits at ~15 MB/s.
- Row-band region updates: e.g. 241 KB in ~16 ms, 102 KB in ~6.7 ms, 46 KB in ~3.7 ms; each write also costs ~0.35 ms of control-transfer overhead.
- With coalesced full-width row bands capped at 30 pushes/s, the current proof run averaged **5.89 MB/s** at **28.14 pushes/s** in its 22 s recording window (peaks under 10 MB/s on this layout, 0 retries), leaving link headroom; 60 Hz full frames would require 72 MB/s and are impossible on this link.

## Touch report (`0x33`, 8 bytes)

```
[state, tag, x_lo, x_hi, y_lo, y_hi, 0, 0]
```

- `state`: `1` finger down/moving (intermediate drag points also arrive as 1), `2` lift, `0` idle/trailing report.
- `tag`: nonzero marker byte (`0xEA`/`0xED` on units seen); WigiMod ignores its value.
- `x`, `y`: unsigned 16-bit little-endian panel coordinates (0..1015, 0..591). WigiMod maps them into the logical canvas by adding the 4 px inset.
- A quick tap normally reads `1, 2, 0`. Contact bounce and premature lifts occur, so WigiMod's gesture recognizer holds a lift for a 90 ms grace window before emitting a tap; a horizontal drag ≥70 px never becomes a tap; holding still ≥0.55 s emits one long-press event and suppresses the later tap. A state transition from `1` straight to `0` is treated as a lift at the last coordinates.

## Quirks and recovery

1. **512-byte short write.** After some page/show transitions (and often the very first write after connecting), the panel accepts one 512-byte bulk packet and then NAKs the rest until timeout. Sending `0x63` clears the pending-write state and the same region write then succeeds in full on the same connection. WigiMod retries a failed region write up to 3 times after `0x63`, with a 300 ms bulk timeout; the current proof run recorded 0 retries. Without this recovery the panel shows random coloured bands/boxes from a half-written region.
2. **Single region, single owner.** Overlapping multi-region overlays corrupted the panel on this unit; the working transport is one full-page region with row-band writes. Claiming interface 0 is exclusive; a second process receives `EBUSY`. The touch poller and display sender share one `WigiDashLink` handle and one `RLock`; the `0x61` header and its bulk payload are kept atomic with respect to `0x33` touch reads.
3. **No replug needed here.** Community tools mention panels stuck on their boot logo after vendor software/firmware work; this unit enumerated in application mode (`WD`) and did not need a physical replug.

## References

- ElmorLabs `Linux_WigiDash_Package` (`wigi_linux`, symbols `EUsbIf::WriteToWidget`, `Wigidash_worker::initialize`, `GetClickInfo`): page/region, write, show and touch request shapes.
- `gosseljl/wigidash-linux` `wigidash-protocol.md` and `shatteredeagle/wigix` `docs/protocol.md`: control-transfer types, RGB565 layout, touch report and page commands.
- `OpenWigiDash/OpenWigiDashManager` `docs/protocol.md`: page transitions, row-offset updates and measured full-frame/band timings.

Measurements and recovery behaviour above are WigiMod's own on this Fedora host and WigiDash unit. Protocol details are included for interoperability; no vendor code or firmware is redistributed.
