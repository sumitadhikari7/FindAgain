import unittest
import sqlite3
from contextlib import closing
from unittest.mock import patch

from findagain.answer import AnswerDraft, generate_answer
from findagain.answer_evidence import clean_excerpt, number_tokens, quote_candidates, verify_sources
from findagain.document_evidence import scan_documents
from findagain.pdf_reader import passage_rectangles
from findagain.pdf_sections import named_subjects, read_labeled_section
from findagain.search import SearchResult, resolve_identifiers
from findagain.storage import initialize_database


def hit(file_id, passage, page=1):
    return SearchResult(f"file-{file_id}.pdf", f"/file-{file_id}.pdf", page, passage, 1.0, file_id, passage)


class AnswerTests(unittest.TestCase):
    def test_labeled_columns_keep_the_requested_subject_and_section(self):
        import pymupdf

        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((240, 40), "Model D")
            page.insert_text((72, 90), "Maintenance:")
            page.insert_text((340, 90), "Warranty:")
            page.insert_text((72, 120), "Inspect the filter monthly.")
            page.insert_text((340, 120), "Coverage lasts one year.")
            section = read_labeled_section(page, "model d", {"maintenance"})
            self.assertEqual(section, ("Model D", "Maintenance:", "Inspect the filter monthly."))
            self.assertIsNone(read_labeled_section(page, "model b", {"maintenance"}))
            rects = passage_rectangles(page, "Maintenance: Inspect the filter monthly.")
            self.assertTrue(rects)
            self.assertLess(max(rect.x1 for rect in rects), 340)
        self.assertEqual(named_subjects("Maintenance of Model D2"), {"model d2"})

    def test_identifier_spacing_uses_indexed_phrases(self):
        with closing(sqlite3.connect(":memory:")) as c:
            initialize_database(c)
            c.execute("INSERT INTO files VALUES (1, '/sample.txt', 'sample.txt', 'text')")
            c.execute("INSERT INTO extracted_text (file_id, text) VALUES (1, ?)",
                      ("Compressor X7 and Compressor X70 have different ratings. Omega T2 has an adapter. "
                       "The catalog lists both Atlas Q2 and AtlasQ 2. RouterZ3 is a product name.",))
            self.assertEqual(resolve_identifiers(c, "rating of compressorx7"),
                             ("rating of compressor x7", {"compressor x7"}))
            self.assertEqual(resolve_identifiers(c, "rating of compressor x7"),
                             ("rating of compressor x7", {"compressor x7"}))
            self.assertEqual(resolve_identifiers(c, "omegat2"), ("omega t2", {"omega t2"}))
            for token in ("compressorx8", "atlasq2", "RouterZ3"):
                self.assertEqual(resolve_identifiers(c, token), (token, set()))

    def test_unknown_explicit_identifier_cannot_answer_from_neighboring_model(self):
        question = "How often should filters be inspected for Compressor X9?"
        with closing(sqlite3.connect(":memory:")) as c:
            initialize_database(c)
            _, subjects = resolve_identifiers(c, question)
            self.assertEqual(subjects, {"compressor x9"})
            self.assertEqual(resolve_identifiers(c, "compare X7 and X9")[1], set())

        candidates = [hit(1, "Compressor X7 requires a filter inspection every 28 days.")]
        with patch("findagain.answer.ask_ollama", side_effect=AssertionError("wrong model scope")):
            self.assertIsNone(generate_answer(question, candidates, subjects).text)

    def test_claim_citations_only_link_to_supplied_sources(self):
        hits = [hit(1, "North route: 12 km."), hit(2, "South route: 18 km."), hit(3, "Cafe closes at noon.")]
        draft = AnswerDraft(claims=[
            {"text": "South route is 18 km.", "source_ids": [2]},
            {"text": "North route is 12 km.", "source_ids": [1]},
        ])
        with patch("findagain.answer.ask_ollama", return_value=draft), patch(
            "findagain.hybrid.relevance_scores", return_value=[5.0, 4.0],
        ), patch("findagain.answer.verify_sources", side_effect=[[2], [1]]):
            result = generate_answer("How long are the routes?", hits)

        self.assertEqual(result.text, "South route is 18 km.")
        self.assertEqual(result.points, ["North route is 12 km."])
        self.assertEqual([source.file_id for source in result.sources], [2, 1])
        self.assertEqual(result.source_refs, [[1], [2]])

    def test_unknown_citation_withholds_answer(self):
        draft = AnswerDraft(claims=[{"text": "The gate opens at nine.", "source_ids": [2]}])
        with patch("findagain.answer.ask_ollama", return_value=draft), patch(
            "findagain.answer.relevant_quotations", return_value=[],
        ):
            self.assertIsNone(generate_answer("When does the gate open?", [hit(1, "Gate hours vary.")]).text)

    def test_failed_verification_withholds_whole_answer(self):
        draft = AnswerDraft(claims=[{"text": "The gate closes at noon.", "source_ids": [1]}])
        with patch("findagain.answer.ask_ollama", return_value=draft), patch(
            "findagain.answer.verify_sources", return_value=[],
        ), patch("findagain.answer.relevant_quotations", return_value=[]):
            result = generate_answer("When does the gate close?", [hit(1, "The gate opens at noon.")])
        self.assertIsNone(result.text)
        self.assertEqual(result.sources, [])

    def test_excerpts_are_labeled_when_a_draft_cannot_be_verified(self):
        quote = "Members can use the maintenance hall on Saturday."
        with patch("findagain.answer.ask_ollama", return_value=None), patch(
            "findagain.answer.relevant_quotations", return_value=[(1, quote)],
        ):
            result = generate_answer("When can members use the hall?", [hit(1, quote)])
        self.assertTrue(result.extractive)
        self.assertEqual((result.text, result.sources[0].quote, result.source_refs), (quote, quote, [[1]]))

    def test_direct_quote_uses_the_correct_source(self):
        passages = ["The roster lists the staff.", "The hall is open on Saturday."]
        with patch("findagain.answer_evidence.load_verifier", side_effect=AssertionError("unexpected inference")):
            self.assertEqual(verify_sources("The hall is open on Saturday.", passages, [1]), [2])

    def test_empty_evidence_does_not_call_generator(self):
        with patch("findagain.answer.ask_ollama", side_effect=AssertionError("unexpected model call")):
            self.assertIsNone(generate_answer("When does the gate open?", []).text)

    def test_question_scope_cannot_be_replaced_with_different_evidence(self):
        evidence = [hit(1, "The gate closes at noon on Saturday.")]
        with patch("findagain.answer.ask_ollama", side_effect=AssertionError("wrong question scope")):
            self.assertIsNone(generate_answer("When does the gate close on Friday?", evidence).text)

    def test_fallback_retains_only_the_named_subject(self):
        wrong = "Model B requires a monthly filter inspection."
        right = "Model D requires a weekly filter inspection."
        candidates = [hit(1, wrong), hit(2, right)]
        with patch("findagain.answer.ask_ollama", return_value=None) as generator, patch(
            "findagain.answer.relevant_quotations", return_value=[(1, wrong), (1, right)],
        ):
            result = generate_answer("What inspection does Model D need?", candidates)
        generator.assert_called_once_with("What inspection does Model D need?", [right])
        self.assertEqual([item.quote for item in result.sources], [right])
        self.assertEqual(result.sources[0].file_id, 2)

    def test_numbers_are_checked_before_model_inference(self):
        self.assertEqual(number_tokens("The balance fell −1,245.5, or 20 percent."), {"-1245.5", "20%"})
        with patch("findagain.answer_evidence.load_verifier", side_effect=AssertionError("unexpected inference")):
            self.assertEqual(verify_sources("The target is 20 percent.", ["The target is 12%."], [1]), [])
            self.assertEqual(verify_sources("The gate closes at 13:30 UTC.", ["Hours are 08:30–13:15 UTC."], [1]), [])

    def test_excerpt_preserves_document_structure(self):
        passage = "Equipment limits\n\n1. Pump A: 12 bar\n2. Pump B: 18 bar\nThe hall is\nclosed on Sundays."
        self.assertEqual(
            clean_excerpt(hit(1, passage)),
            "Equipment limits\n1. Pump A: 12 bar\n2. Pump B: 18 bar\nThe hall is closed on Sundays.",
        )

    def test_excerpt_removes_boilerplate_headings_before_quotes_are_selected(self):
        statement = "Thus, the system monitors water levels throughout the day."
        for heading in ("Summary", "SUMMARY (continued):", "Introduction of Pumps (contd.)", "Introduction to Pumps"):
            with self.subTest(heading=heading):
                excerpt = clean_excerpt(hit(1, f"{heading}\n\n{statement}"))
                self.assertEqual(excerpt, statement)
                self.assertEqual(quote_candidates(excerpt), [statement])

    def test_heading_removal_preserves_sentences_and_subject_labels(self):
        passage = "Introduction to Pumps is available online.\n1. Pump A\n• Monitors pressure during operation."
        self.assertEqual(clean_excerpt(hit(1, passage)), passage)

    def test_grouped_excerpt_keeps_the_subject_with_the_details(self):
        slide = "Check the pump\n• Inspect the inlet for debris.\n• Check the gauge for pressure."
        self.assertEqual(quote_candidates(slide), [slide])

    def test_document_scan_can_find_a_page_far_from_the_anchor(self):
        import numpy as np

        pages = [(number, f"Page {number} text") for number in range(1, 36)]
        passages = tuple((number, text, "Inspection", text) for number, text in pages)
        vectors = np.arange(1, len(pages) + 1).reshape(-1, 1)
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("CREATE TABLE extracted_text (file_id, page_number, text)")
            connection.executemany("INSERT INTO extracted_text VALUES (1, ?, ?)", pages)
            with patch("findagain.document_evidence._document_passages", return_value=(passages, vectors)) as cached, patch(
                "findagain.semantic.load_model",
            ) as model, patch("findagain.hybrid.relevance_scores", return_value=[4.0] * 28):
                model.return_value.encode.return_value = np.array([1.0])
                results = scan_documents(connection, "What needs inspection?", [hit(1, "Inspect the equipment.")])
        cached.assert_called_once_with(tuple(pages))
        self.assertEqual(results[0].page_number, 35)


if __name__ == "__main__":
    unittest.main()
