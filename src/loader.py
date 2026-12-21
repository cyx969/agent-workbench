"""规范库解析：Markdown 二级标题 -> 带条文编号的 Document。"""

from pathlib import Path

from langchain_core.documents import Document

DEFAULT_SOURCE = "水利工程运维规范库（示例）"


def load_specs(path: str | Path, source: str = DEFAULT_SOURCE) -> list[Document]:
    text = Path(path).read_text(encoding="utf-8")
    docs: list[Document] = []
    clause_id: str | None = None
    title = ""
    buffer: list[str] = []

    def flush() -> None:
        if clause_id is None:
            return
        content = "\n".join(buffer).strip()
        if content:
            docs.append(
                Document(
                    page_content=content,
                    metadata={"clause_id": clause_id, "title": title, "source": source},
                )
            )

    for line in text.splitlines():
        if line.startswith("## "):
            flush()
            clause_id, _, title = line[3:].strip().partition(" ")
            title = title.strip()
            buffer = []
        elif clause_id is not None:
            buffer.append(line)
    flush()
    return docs
