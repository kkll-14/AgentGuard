"""只处理文本，不导入、解析为指令或执行仓库内容。"""

import re

SECRET = re.compile(
    r"(?is)-----BEGIN [^-\r\n]*PRIVATE KEY-----.*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)"
    r"|(?i:bearer)\s+[^\s,;]+|(?:sk-|ghp_|github_pat_|AKIA)[\w.-]{8,}"
    r"|eyJ[\w-]+\.[\w-]+\.[\w-]+"
    r"|(?:api[_-]?key|password|passwd|secret|access[_-]?token|token)[\"']?\s*[:=]\s*[^\r\n]+"
    r"|[a-z]{1,20}://[^\s/@]+:[^\s/@]+@"
)


def redact(text):
    text = SECRET.sub("[REDACTED]", text)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "", text)
