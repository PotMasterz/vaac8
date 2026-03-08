# Setup Guide — Face Recognition Photo Sorter

## 1. Create a Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click the project dropdown at the top → **New Project**
3. Name it something like `photo-sorter` → click **Create**
4. Make sure the new project is selected in the dropdown

## 2. Enable the Google Drive API

1. In the Cloud Console, go to **APIs & Services → Library**
2. Search for **Google Drive API**
3. Click on it → click **Enable**

## 3. Configure OAuth Consent Screen

1. Go to **APIs & Services → OAuth consent screen**
2. Select **External** → click **Create**
3. Fill in the required fields:
   - **App name**: `Photo Sorter`
   - **User support email**: your email
   - **Developer contact email**: your email
4. Click **Save and Continue**
5. On the **Scopes** page, click **Add or Remove Scopes**
   - Add `https://www.googleapis.com/auth/drive`
   - Click **Update** → **Save and Continue**
6. On the **Test users** page, click **Add Users**
   - Add your own Google email address
   - Click **Save and Continue**
7. Click **Back to Dashboard**

## 4. Create OAuth 2.0 Credentials

1. Go to **APIs & Services → Credentials**
2. Click **+ Create Credentials → OAuth client ID**
3. Application type: **Desktop app**
4. Name: `Photo Sorter Desktop`
5. Click **Create**
6. Click **Download JSON** on the popup
7. Rename the downloaded file to `credentials.json`
8. Place it in the same directory as `face_sorter.py`

## 5. Install System Dependencies

The `face_recognition` library requires `dlib`, which needs `cmake` and a C++ compiler.

### Ubuntu/Debian:
```bash
sudo apt-get update
sudo apt-get install -y cmake build-essential python3-dev
```

### macOS:
```bash
brew install cmake
```

### Windows:
- Install [Visual Studio Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/)
- Install [CMake](https://cmake.org/download/) and add to PATH

## 6. Install Python Dependencies

```bash
pip install -r requirements.txt
```

If `dlib` fails to install, try:
```bash
pip install dlib
pip install face-recognition
```

## 7. Run the Script

```bash
python face_sorter.py
```

On the first run:
1. A browser window will open asking you to sign in to Google
2. Select your Google account (the one you added as a test user)
3. You may see a "This app isn't verified" warning — click **Continue**
4. Grant access to Google Drive
5. The browser will show "The authentication flow has completed" — you can close it
6. A `token.json` file will be created (so you won't need to re-authenticate next time)

## Troubleshooting

- **"Access blocked" error**: Make sure you added your email as a test user in step 3.6
- **`dlib` won't install**: Ensure cmake and a C++ compiler are installed
- **"File not found: credentials.json"**: Make sure the file is in the same directory as `face_sorter.py`
- **Token expired**: Delete `token.json` and run the script again to re-authenticate
