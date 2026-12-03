"""檢查 Django 能否連接 Ollama，並示範向量相似度。

用法（測試版）：
    docker compose exec web python manage.py check_ollama
"""
import math

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from reports.embeddings import EmbeddingError, chat_url, embed, installed_models, ollama_version
from reports.models import EMBED_DIM

SAMPLES = [
    "間牆 2 小時",
    "Partition wall 2 hour",
    "Ceiling 1 hour",
]


def cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


class Command(BaseCommand):
    help = "檢查能否連接 Ollama，並計算幾句示範文字的相似度。"

    def handle(self, *args, **options):
        self.stdout.write(f"Ollama 網址：{settings.FB_OLLAMA_URL}")
        self.stdout.write(f"向量模型：  {settings.FB_EMBED_MODEL}（資料庫向量長度 {EMBED_DIM}）")
        try:
            self.stdout.write(f"Ollama 版本：{ollama_version()}")
            vectors = embed(SAMPLES)
        except EmbeddingError as e:
            raise CommandError(str(e))

        self.stdout.write(self.style.SUCCESS(f"[OK] 取得 {len(vectors)} 個向量，每個長度 {len(vectors[0])}"))
        self.stdout.write("相似度（越接近 1 越相似）：")
        for i in range(1, len(SAMPLES)):
            score = cosine(vectors[0], vectors[i])
            self.stdout.write(f"  「{SAMPLES[0]}」vs「{SAMPLES[i]}」：{score:.3f}")

        # AI 回答用的生成模型
        model = settings.FB_CHAT_MODEL
        if not model:
            self.stdout.write("AI 回答：未設定（FB_CHAT_MODEL 是空的）")
            return
        url = chat_url()
        if url != settings.FB_OLLAMA_URL.rstrip("/"):
            self.stdout.write(f"AI 回答用另一個 Ollama：{url}（FB_CHAT_OLLAMA_URL）")
        try:
            names = installed_models(base=url)
        except EmbeddingError as e:
            raise CommandError(str(e))
        wanted = model if ":" in model else f"{model}:latest"
        if wanted in names:
            self.stdout.write(self.style.SUCCESS(f"[OK] AI 回答模型 {model} 已下載"))
        else:
            self.stdout.write(self.style.WARNING(
                f"[!] Ollama 未有 AI 回答模型 {model}。請在 Windows 執行：ollama pull {model}"
                f"\n    已下載的模型：{', '.join(names) or '（沒有）'}"))
