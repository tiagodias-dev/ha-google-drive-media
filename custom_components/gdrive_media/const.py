DOMAIN = "gdrive_media"
SCOPES = (
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
)
SCOPE = " ".join(SCOPES)
STATIC_URL = "/gdrive_media_static"
OAUTH2_AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
OAUTH2_TOKEN = "https://oauth2.googleapis.com/token"
API_BASE = "https://www.googleapis.com/drive/v3"
FOLDER_MIME = "application/vnd.google-apps.folder"
FILE_FIELDS = "id,name,mimeType,thumbnailLink,size,modifiedTime"
CONF_FOLDERS = "folders"
ROOT_ID = "root"
CONF_HIDDEN_SOURCES = "hidden_sources"
CONF_RADIO_COUNTRY_FIRST = "radio_country_first"
CONF_RADIO_COUNTRY_ONLY = "radio_country_only"
