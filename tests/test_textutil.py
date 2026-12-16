from skillab_test.textutil import content_words, find_paths, overlap, stem, top_keywords


def test_stem_matches_plurals_and_verbs():
    assert stem("files") == stem("file")
    assert stem("pages") == stem("page")
    assert stem("summarizing") == stem("summarize")
    assert stem("libraries") == "library"


def test_find_paths():
    assert find_paths("Summarize data/sales.csv and report.pdf, not https://x.io/a.html") == ["data/sales.csv", "report.pdf"]
    assert find_paths("open C:\\work\\a.txt and /tmp/b.log") == ["C:\\work\\a.txt", "/tmp/b.log"]


def test_content_words_reduce_paths_to_extension():
    assert content_words("Please summarize data/sales.csv for me") == ["summarize", "csv"]


def test_overlap_and_keywords():
    assert overlap("Delete the temp files", "delete temporary files, temp junk") == 3
    assert top_keywords(["extract text from a.pdf", "pages in b.pdf"], exclude={"text"}) == ["pdf", "extract", "pages"]
