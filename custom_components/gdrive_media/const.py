DOMAIN = "gdrive_media"
SCOPES = (
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/gmail.modify",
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
CONF_AI_TASK = "ai_task_entity"
DEFAULT_AI_TASK = "ai_task.claude_ai_task"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
APP_PROP = "gdrive_media"
SIGNAL_FATURAS = f"{DOMAIN}_faturas_updated"
SIGNAL_DESPENSA = f"{DOMAIN}_despensa_updated"
