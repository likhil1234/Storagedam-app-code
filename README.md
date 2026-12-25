# StorageDam

A lightweight, passphrase-indexed cloud clipboard and media vault backed by a private GitHub repository.

## Setup

1. Create a **private GitHub repository** (e.g., `vaultdrop-storage`) and initialize it with a `README.md`.
2. Generate a **Fine-Grained Personal Access Token** on GitHub:
   - Go to **Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens**
   - Select only your private storage repo
   - Under **Repository permissions**, grant **Contents: Read and write**
3. Rename `.env.example` to `.env` and fill in your `GITHUB_TOKEN` and `GITHUB_REPO`.
4. Install dependencies and run:
   ```bash
   pip install -r requirements.txt
   python app.py
   ```
5. Open `http://127.0.0.1:5000` in your browser.
