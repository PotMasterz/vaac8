#!/usr/bin/env python3
"""
Face Recognition Photo Sorter for Google Drive

Sorts unsorted photos from a Google Drive source folder into person-specific
destination folders using face recognition. Each destination folder contains
reference photos used to build face profiles.

Usage:
    1. Follow SETUP_GUIDE.md to configure Google Cloud credentials
    2. Place credentials.json in this directory
    3. Run: python face_sorter.py
"""

import io
import os
import sys
import tempfile
import time
from collections import defaultdict

import face_recognition
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from PIL import Image

# ── Configuration ──────────────────────────────────────────────────────────────

SOURCE_FOLDER_ID = "1dt_vNa4ZnTsZyoSjVfE7pqnR98lmFXSZ"
DEST_PARENT_FOLDER_ID = "1NI_4-_JOryt6DIDBm8qup_Z7TBErRoxX"
SCOPES = ["https://www.googleapis.com/auth/drive"]
TOLERANCE = 0.6
TEST_RUN_COUNT = 5

IMAGE_MIMETYPES = [
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/bmp",
    "image/gif",
    "image/heic",
]

CREDENTIALS_FILE = "credentials.json"
TOKEN_FILE = "token.json"

# ── Google Drive Authentication ────────────────────────────────────────────────


def authenticate():
    """Authenticate with Google Drive API using OAuth2 and return the service."""
    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                print(f"ERROR: '{CREDENTIALS_FILE}' not found.")
                print("Please follow SETUP_GUIDE.md to set up Google Cloud credentials.")
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, "w") as token:
            token.write(creds.to_json())

    service = build("drive", "v3", credentials=creds)
    print("Authenticated with Google Drive successfully.\n")
    return service


# ── Google Drive Helpers ───────────────────────────────────────────────────────


def api_call_with_retry(func, max_retries=3):
    """Execute a Google Drive API call with exponential backoff on failure."""
    for attempt in range(max_retries + 1):
        try:
            return func()
        except Exception as e:
            if attempt == max_retries:
                raise
            wait = 2 ** (attempt + 1)
            print(f"  API error (attempt {attempt + 1}/{max_retries}): {e}. Retrying in {wait}s...")
            time.sleep(wait)


def list_folders(service, parent_id):
    """List all subfolders in a Google Drive folder."""
    folders = []
    page_token = None

    while True:
        query = f"'{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
        results = api_call_with_retry(
            lambda: service.files()
            .list(q=query, fields="nextPageToken, files(id, name)", pageToken=page_token, pageSize=100)
            .execute()
        )
        folders.extend(results.get("files", []))
        page_token = results.get("nextPageToken")
        if not page_token:
            break

    return sorted(folders, key=lambda f: f["name"])


def list_image_files(service, folder_id, recursive=False):
    """List all image files in a Google Drive folder. Optionally recurse into subfolders."""
    images = []
    page_token = None

    mime_query = " or ".join(f"mimeType='{m}'" for m in IMAGE_MIMETYPES)
    query = f"'{folder_id}' in parents and ({mime_query}) and trashed=false"

    while True:
        results = api_call_with_retry(
            lambda: service.files()
            .list(q=query, fields="nextPageToken, files(id, name, mimeType)", pageToken=page_token, pageSize=100)
            .execute()
        )
        images.extend(results.get("files", []))
        page_token = results.get("nextPageToken")
        if not page_token:
            break

    if recursive:
        subfolders = list_folders(service, folder_id)
        for subfolder in subfolders:
            images.extend(list_image_files(service, subfolder["id"], recursive=True))

    return images


def download_file(service, file_id, dest_path):
    """Download a file from Google Drive to a local path."""
    request = service.files().get_media(fileId=file_id)
    with open(dest_path, "wb") as f:
        downloader = MediaIoBaseDownload(f, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def file_exists_in_folder(service, file_name, folder_id):
    """Check if a file with the given name already exists in a folder."""
    escaped_name = file_name.replace("'", "\\'")
    query = f"name='{escaped_name}' and '{folder_id}' in parents and trashed=false"
    results = api_call_with_retry(
        lambda: service.files().list(q=query, fields="files(id)", pageSize=1).execute()
    )
    return len(results.get("files", [])) > 0


def copy_file_to_folder(service, file_id, file_name, dest_folder_id):
    """Copy a file to a destination folder using server-side copy."""
    body = {"name": file_name, "parents": [dest_folder_id]}
    api_call_with_retry(
        lambda: service.files().copy(fileId=file_id, body=body, fields="id").execute()
    )


def get_or_create_folder(service, folder_name, parent_id):
    """Get an existing folder by name, or create it if it doesn't exist."""
    escaped_name = folder_name.replace("'", "\\'")
    query = (
        f"name='{escaped_name}' and '{parent_id}' in parents "
        f"and mimeType='application/vnd.google-apps.folder' and trashed=false"
    )
    results = api_call_with_retry(
        lambda: service.files().list(q=query, fields="files(id)", pageSize=1).execute()
    )
    files = results.get("files", [])
    if files:
        return files[0]["id"]

    metadata = {
        "name": folder_name,
        "mimeType": "application/vnd.google-apps.folder",
        "parents": [parent_id],
    }
    folder = api_call_with_retry(
        lambda: service.files().create(body=metadata, fields="id").execute()
    )
    print(f"  Created folder: {folder_name}")
    return folder["id"]


# ── Face Recognition ──────────────────────────────────────────────────────────


def load_image_for_recognition(file_path):
    """Load an image file and convert to RGB numpy array for face_recognition."""
    try:
        img = Image.open(file_path)
        img = img.convert("RGB")
        temp_path = file_path + "_converted.jpg"
        img.save(temp_path, "JPEG")
        image = face_recognition.load_image_file(temp_path)
        os.remove(temp_path)
        return image
    except Exception:
        return face_recognition.load_image_file(file_path)


def build_face_database(service, person_folders):
    """
    Build a face encoding database from reference photos in each person folder.

    Returns: {
        person_name: {
            "folder_id": str,
            "encodings": [numpy.array, ...]
        }
    }
    """
    face_db = {}
    total_folders = len(person_folders)

    print(f"Building face database from {total_folders} person folders...\n")

    for i, folder in enumerate(person_folders, 1):
        name = folder["name"]
        folder_id = folder["id"]
        print(f"  [{i}/{total_folders}] Loading faces for: {name}...", end=" ", flush=True)

        images = list_image_files(service, folder_id)
        encodings = []
        photos_with_faces = 0

        with tempfile.TemporaryDirectory() as tmp_dir:
            for img_file in images:
                try:
                    ext = os.path.splitext(img_file["name"])[1] or ".jpg"
                    tmp_path = os.path.join(tmp_dir, f"ref_{img_file['id']}{ext}")
                    download_file(service, img_file["id"], tmp_path)

                    image = load_image_for_recognition(tmp_path)
                    face_encs = face_recognition.face_encodings(image)

                    if face_encs:
                        encodings.extend(face_encs)
                        photos_with_faces += 1
                except Exception as e:
                    print(f"\n    Warning: Failed to process reference photo '{img_file['name']}': {e}")

        face_db[name] = {"folder_id": folder_id, "encodings": encodings}
        print(f"found {len(encodings)} face(s) from {photos_with_faces}/{len(images)} photo(s)")

    print(f"\nFace database complete. {sum(len(v['encodings']) for v in face_db.values())} total encodings "
          f"across {total_folders} people.\n")
    return face_db


def match_faces(image_path, face_db, tolerance=TOLERANCE):
    """
    Match faces in an image against the face database.

    Returns:
        list of matched person names. Empty list if faces found but none match.
        ["__NO_FACE__"] if no faces detected at all.
    """
    image = load_image_for_recognition(image_path)
    face_encodings = face_recognition.face_encodings(image)

    if not face_encodings:
        return ["__NO_FACE__"]

    matched_people = set()

    for face_encoding in face_encodings:
        for person_name, data in face_db.items():
            if not data["encodings"]:
                continue

            matches = face_recognition.compare_faces(
                data["encodings"], face_encoding, tolerance=tolerance
            )
            if any(matches):
                distances = face_recognition.face_distance(data["encodings"], face_encoding)
                min_distance = min(distances)
                if min_distance <= tolerance:
                    matched_people.add(person_name)

    return list(matched_people)


# ── Photo Processing ──────────────────────────────────────────────────────────


def process_photos(service, face_db, unrecognised_folder_id, all_photos, test_run=True):
    """
    Process photos from the source folder, matching faces and copying to folders.

    Returns: stats dict with counts per person/category.
    """
    photos_to_process = all_photos[:TEST_RUN_COUNT] if test_run else all_photos
    total = len(photos_to_process)
    mode = "TEST RUN" if test_run else "FULL RUN"

    print(f"\n{'='*60}")
    print(f"  {mode}: Processing {total} photo(s)")
    print(f"{'='*60}\n")

    stats = defaultdict(int)
    failed_photos = []

    with tempfile.TemporaryDirectory() as tmp_dir:
        for i, photo in enumerate(photos_to_process, 1):
            photo_name = photo["name"]
            photo_id = photo["id"]

            try:
                ext = os.path.splitext(photo_name)[1] or ".jpg"
                tmp_path = os.path.join(tmp_dir, f"process_{photo_id}{ext}")
                download_file(service, photo_id, tmp_path)

                matches = match_faces(tmp_path, face_db)

                # Clean up temp file after processing
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

                if matches == ["__NO_FACE__"]:
                    # No face detected at all
                    if not file_exists_in_folder(service, photo_name, unrecognised_folder_id):
                        copy_file_to_folder(service, photo_id, photo_name, unrecognised_folder_id)
                    stats["Unrecognised (no face)"] += 1
                    print(f"  [{i}/{total}] {photo_name} — no face detected — copied to Unrecognised")

                elif not matches:
                    # Faces detected but none matched
                    if not file_exists_in_folder(service, photo_name, unrecognised_folder_id):
                        copy_file_to_folder(service, photo_id, photo_name, unrecognised_folder_id)
                    stats["Unrecognised (no match)"] += 1
                    print(f"  [{i}/{total}] {photo_name} — face(s) found but no match — copied to Unrecognised")

                else:
                    # Matched one or more people
                    copied_to = []
                    for person_name in matches:
                        dest_folder_id = face_db[person_name]["folder_id"]
                        if not file_exists_in_folder(service, photo_name, dest_folder_id):
                            copy_file_to_folder(service, photo_id, photo_name, dest_folder_id)
                            copied_to.append(person_name)
                        else:
                            copied_to.append(f"{person_name} (skipped, exists)")
                        stats[person_name] += 1

                    matched_str = ", ".join(matches)
                    print(f"  [{i}/{total}] {photo_name} — matched: {matched_str} — copying to {len(matches)} folder(s)")

            except Exception as e:
                failed_photos.append((photo_name, str(e)))
                stats["ERRORS"] += 1
                print(f"  [{i}/{total}] {photo_name} — ERROR: {e}")

    return dict(stats), failed_photos


def print_summary(stats, failed_photos):
    """Print a summary of the sorting results."""
    print(f"\n{'='*60}")
    print("  SUMMARY")
    print(f"{'='*60}\n")

    # Separate person stats from special categories
    special_keys = {"Unrecognised (no face)", "Unrecognised (no match)", "ERRORS"}
    person_stats = {k: v for k, v in sorted(stats.items()) if k not in special_keys}
    unrecognised_no_face = stats.get("Unrecognised (no face)", 0)
    unrecognised_no_match = stats.get("Unrecognised (no match)", 0)
    errors = stats.get("ERRORS", 0)

    if person_stats:
        print("  Person folders:")
        for name, count in person_stats.items():
            print(f"    {name:<40} {count:>4} photo(s)")

    total_unrecognised = unrecognised_no_face + unrecognised_no_match
    print(f"\n  Unrecognised (no face detected):       {unrecognised_no_face:>4}")
    print(f"  Unrecognised (face, no match):          {unrecognised_no_match:>4}")
    print(f"  Total Unrecognised:                     {total_unrecognised:>4}")

    if errors:
        print(f"\n  Errors:                                 {errors:>4}")
        print("  Failed photos:")
        for name, err in failed_photos:
            print(f"    - {name}: {err}")

    total_processed = sum(stats.values()) - errors
    print(f"\n  Total photos processed successfully:    {total_processed:>4}")
    print(f"{'='*60}\n")


# ── Main ──────────────────────────────────────────────────────────────────────


def main():
    print("=" * 60)
    print("  Face Recognition Photo Sorter for Google Drive")
    print("=" * 60)
    print()

    # Step 1: Authenticate
    print("Step 1: Authenticating with Google Drive...")
    service = authenticate()

    # Step 2: List person folders
    print("Step 2: Listing person folders in destination...")
    person_folders = list_folders(service, DEST_PARENT_FOLDER_ID)
    print(f"  Found {len(person_folders)} person folders.\n")

    if not person_folders:
        print("ERROR: No person folders found in the destination parent folder.")
        print(f"  Folder ID: {DEST_PARENT_FOLDER_ID}")
        sys.exit(1)

    for folder in person_folders:
        print(f"    - {folder['name']}")
    print()

    # Step 3: Build face database
    print("Step 3: Building face database from reference photos...")
    face_db = build_face_database(service, person_folders)

    # Check for people with no encodings
    empty_people = [name for name, data in face_db.items() if not data["encodings"]]
    if empty_people:
        print(f"WARNING: {len(empty_people)} person folder(s) have no usable face encodings:")
        for name in empty_people:
            print(f"    - {name}")
        print()

    # Step 4: Get or create Unrecognised folder
    print("Step 4: Preparing Unrecognised folder...")
    unrecognised_folder_id = get_or_create_folder(service, "Unrecognised", DEST_PARENT_FOLDER_ID)
    print(f"  Unrecognised folder ready.\n")

    # Step 5: List all source photos
    print("Step 5: Listing photos in source folder (including subfolders)...")
    all_photos = list_image_files(service, SOURCE_FOLDER_ID, recursive=True)
    print(f"  Found {len(all_photos)} photos to process.\n")

    if not all_photos:
        print("No photos found in the source folder. Nothing to do.")
        return

    # Step 6: Test run
    print("Step 6: Running test on first 5 photos...")
    test_stats, test_failed = process_photos(
        service, face_db, unrecognised_folder_id, all_photos, test_run=True
    )
    print_summary(test_stats, test_failed)

    # Ask for confirmation
    remaining = len(all_photos) - TEST_RUN_COUNT
    if remaining <= 0:
        print("All photos have been processed in the test run. Done!")
        return

    print(f"There are {remaining} more photo(s) to process.")
    response = input("Do you want to continue with the full run? (yes/no): ").strip().lower()
    if response not in ("yes", "y"):
        print("Full run cancelled. Test run results are saved.")
        return

    # Step 7: Full run (all photos, including the ones already processed in test)
    # We process all photos but the duplicate check will skip already-copied ones
    print("\nStep 7: Running full processing...")
    full_stats, full_failed = process_photos(
        service, face_db, unrecognised_folder_id, all_photos, test_run=False
    )

    # Step 8: Final summary
    print("\nFinal Results:")
    print_summary(full_stats, full_failed)
    print("Done! All photos have been sorted.")


if __name__ == "__main__":
    main()
