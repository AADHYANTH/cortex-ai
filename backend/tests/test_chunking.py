from app.services.chunking import chunk_code, chunk_markdown, chunk_pages


def test_markdown_chunks_keep_heading_path():
    text = (
        "# Retrieval\n\nHybrid search fuses vector and keyword ranks.\n\n"
        "## Fusion\n\nReciprocal rank fusion uses a constant of 60.\n\n"
        "# Security\n\nSecrets are excluded before indexing.\n"
    )
    chunks = chunk_markdown(text, max_chars=200, overlap=20)
    assert [c.content for c in chunks][0].startswith("Hybrid search")
    paths = [c.heading_path for c in chunks]
    assert paths[0] == "Retrieval"
    assert paths[1] == "Retrieval > Fusion"
    assert paths[-1] == "Security"


def test_long_paragraph_respects_size_and_overlap():
    text = "word " * 600
    chunks = chunk_markdown(text, max_chars=300, overlap=50)
    assert len(chunks) > 2
    assert all(len(c.content) <= 300 for c in chunks)


def test_pdf_chunks_carry_page_numbers():
    pages = [(1, "Page one has the introduction paragraph."), (2, "Page two has the details.")]
    chunks = chunk_pages(pages)
    assert chunks[0].page_from == 1
    assert chunks[-1].page_from == 2


def test_code_chunks_have_line_ranges():
    source = "\n".join(f"line_{i} = {i}" for i in range(300))
    chunks = chunk_code(source, max_lines=100, overlap_lines=10)
    assert chunks[0].line_from == 1
    assert chunks[0].line_to == 100
    assert chunks[1].line_from == 91
    assert chunks[-1].line_to == 300
