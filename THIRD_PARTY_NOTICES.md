# Third-Party Notices

This repository (`creativedictatr/eyecanndy-studio`) is licensed under the MIT License (`LICENSE`).
The following bundled or on-demand third-party assets carry their own licenses:

1. **Poppins Font Family** (`eyecanndy/fonts/Poppins-*.ttf`)
   - License: SIL Open Font License 1.1 (`eyecanndy/fonts/OFL-Poppins.txt`)

2. **Playfair Display Font** (`eyecanndy/fonts/PlayfairDisplay-Italic.ttf`)
   - License: SIL Open Font License 1.1 (`eyecanndy/fonts/OFL-PlayfairDisplay.txt`)

3. **YuNet Face Detector ONNX Weights** (`eyecanndy fetch-faces`, downloaded on demand)
   - Model: OpenCV Zoo `face_detection_yunet_2023mar.onnx`
   - License: MIT License
   - Integrity: Verified against a pinned SHA-256 checksum inside `eyecanndy/faces.py`.

4. **Optional System / Ecosystem Dependencies (Not Bundled)**
   - FFmpeg / FFprobe (system install required on `PATH`)
   - Playwright + Chromium (installed locally via `scripts/install.sh`, pinned default `1.63.0`)
   - Python ML extras (`faster-whisper`, `rembg`, `onnxruntime`), installed only via `scripts/install.sh --ml` or `.[ml]`.
