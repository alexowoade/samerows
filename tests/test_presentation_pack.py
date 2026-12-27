from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def test_presentation_docs_exact_and_linked():
    pitch=(ROOT/"docs/PITCH.md").read_text(); gtm=(ROOT/"docs/GTM.md").read_text(); vid=(ROOT/"docs/VIDEO_SCRIPT.md").read_text()
    readme=(ROOT/"README.md").read_text(); site=(ROOT/"site/index.html").read_text()
    for doc in (pitch,gtm,vid): assert "—" not in doc
    assert "no customers" in pitch and "no customers" in gtm
    assert "8753654-0006" in pitch and "26735 to 16000" in pitch
    assert "0:00 to 0:30" in vid and "dry-run" in vid
    for link in ("docs/PITCH.md","docs/GTM.md","docs/VIDEO_SCRIPT.md"): assert link in readme
    assert "30 second judge path" in site and 'href="#round-log"' in site and 'id="round-log"' in site
    assert site.index("judge-path") < site.index('id="live-test"')
