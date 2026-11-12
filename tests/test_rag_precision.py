import unittest
import sys
import os
import numpy as np
from unittest.mock import MagicMock, patch

# Add project root to path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Scoped mocks applied per-test inside TestRAGPrecision.setUp so we never
# poison sentence_transformers / qdrant_client for subsequent test files.
from zena_mode.rag_pipeline import LocalRAG
from zena_mode.arbitrage import SwarmArbitrator

# patch.dict(sys.modules) evicts modules first imported inside the patch when it stops.
# Native modules cannot be imported twice per process, so load them before any setUp.
for _native in ("torch", "cv2"):
    try:
        __import__(_native)
    except Exception:  # silent-ok: optional native dependency
        pass


class TestRAGPrecision(unittest.TestCase):
    """TestRAGPrecision class."""

    def setUp(self):
        """Setup with isolated sys.modules patches."""
        self.mock_st_mod = MagicMock()
        self.mock_st_mod.__version__ = "2.2.2"
        self.mock_qc_mod = MagicMock()
        self.mock_qc_models_mod = MagicMock()
        self.mock_faiss_mod = MagicMock()

        modules_patcher = patch.dict(
            sys.modules,
            {
                "sentence_transformers": self.mock_st_mod,
                "qdrant_client": self.mock_qc_mod,
                "qdrant_client.models": self.mock_qc_models_mod,
                "faiss": self.mock_faiss_mod,
                "numpy": np,
            },
        )
        modules_patcher.start()
        self.addCleanup(modules_patcher.stop)

        self.mock_cross_encoder_cls = MagicMock()
        self.mock_st_mod.CrossEncoder = self.mock_cross_encoder_cls

        ce_patcher = patch("zena_mode.rag_pipeline.CrossEncoder", self.mock_cross_encoder_cls)
        ce_patcher.start()
        self.addCleanup(ce_patcher.stop)

        # Setup RAG with mocked SentenceTransformer / QdrantClient
        with (
            patch("zena_mode.rag_pipeline.SentenceTransformer") as mock_st,
            patch("zena_mode.rag_pipeline.QdrantClient") as mock_qc,
        ):
            self.rag = LocalRAG(cache_dir=None)
            self.rag.model = mock_st.return_value
            self.rag.qdrant = mock_qc.return_value
            self.rag.advanced_reranker = None  # exercise CrossEncoder rerank path
            self.rag.cross_encoder = None

        self.arbitrator = SwarmArbitrator()

    def test_rag_reranking_complex(self):
        """
        Test re-ranking with 'distractor' chunks.
        Scenario: Query 'Capital of France'
        Chunks:
        1. 'Paris is the capital of France.' (Target)
        2. 'The capital of Texas is Austin.' (Distractor - shares keywords)
        3. 'France is in Europe.' (Related)
        """
        mock_instance = MagicMock()
        self.mock_cross_encoder_cls.return_value = mock_instance

        chunks = [
            {"text": "The capital of Texas is Austin.", "id": "distractor"},
            {"text": "Paris is the capital of France.", "id": "target"},
            {"text": "France is in Europe.", "id": "related"},
        ]

        # Define side_effect to score based on content relevance to "Capital of France"
        def predict_side_effect(pairs):
            """Predict side effect."""
            scores = []
            for query, text in pairs:
                if "Paris" in text:
                    scores.append(0.95)  # High
                elif "Texas" in text:
                    scores.append(0.1)  # Low (Distractor)
                elif "Europe" in text:
                    scores.append(0.5)  # Medium
                else:
                    scores.append(0.0)
            return np.array(scores)

        mock_instance.predict.side_effect = predict_side_effect

        # Act
        reranked = self.rag.rerank("Capital of France", chunks, top_k=3)

        # Assert
        self.assertEqual(len(reranked), 3)
        self.assertEqual(reranked[0]["text"], "Paris is the capital of France.")
        self.assertEqual(reranked[1]["text"], "France is in Europe.")
        self.assertEqual(reranked[2]["text"], "The capital of Texas is Austin.")
        self.assertTrue(reranked[0]["rerank_score"] > reranked[1]["rerank_score"])

    def test_hallucination_verification_mixed(self):
        """
        Test verification with a mixed response (partially supported).
        Context: 'Apples are red. Bananas are yellow.'
        Response: 'Apples are red. Bananas are purple.'
        Expectation: 50% score.
        """
        import sentence_transformers

        MockCrossEncoder = sentence_transformers.CrossEncoder

        mock_nli = MagicMock()
        MockCrossEncoder.return_value = mock_nli

        # Dynamic scoring logic for NLI
        # Pairs are [ [chunk, sentence], ... ]
        # We need to return logits [Contradiction, Entailment, Neutral]
        def nli_side_effect(pairs):
            """Nli side effect."""
            # We predict for a BATCH of pairs (one sentence vs all chunks)
            # We check if ANY chunk entails the sentence

            # Since we iterate sentence by sentence in the implementation code,
            # this `predict` call corresponds to ONE sentence against ALL context chunks.

            batch_logits = []

            # Check the sentence (hypothesis) from the first pair
            # (All pairs in this batch share the same sentence)
            sentence = pairs[0][1]

            for chunk, _ in pairs:
                # Simple keyword matching logic for the mock
                if "Apples are red" in sentence and "Apples are red" in chunk:
                    # ENTAILMENT (Index 1 high)
                    batch_logits.append([-5.0, 5.0, -5.0])
                elif "Bananas" in sentence and "Bananas are yellow" in chunk:
                    if "purple" in sentence:
                        # CONTRADICTION (Index 0 high)
                        batch_logits.append([5.0, -5.0, -5.0])
                    else:
                        # ENTAILMENT
                        batch_logits.append([-5.0, 5.0, -5.0])
                else:
                    # NEUTRAL (Index 2 high) - e.g. unrelated chunk
                    batch_logits.append([-5.0, -5.0, 5.0])

            return np.array(batch_logits)

        mock_nli.predict.side_effect = nli_side_effect

        context_chunks = ["Apples are red.", "Bananas are yellow."]

        # Response has 2 distinct sentences
        response = "Apples are red. Bananas are purple."

        result = self.arbitrator.verify_hallucination(response, context_chunks)

        print(f"DEBUG RESULT: {result}", file=sys.stderr, flush=True)
        # Should be 0.5 because "Apples are red" is supported, "Bananas are purple" is not
        self.assertAlmostEqual(result["score"], 0.5)
        self.assertEqual(len(result["unsupported"]), 1)
        self.assertIn("purple", result["unsupported"][0])

    def test_hallucination_verification_perfect(self):
        """
        Test perfect entailment.
        """
        import sentence_transformers

        MockCrossEncoder = sentence_transformers.CrossEncoder
        mock_nli = MockCrossEncoder.return_value

        def nli_side_effect(pairs):
            """Nli side effect."""
            pairs[0][1]
            batch_logits = []
            for chunk, _ in pairs:
                # Always entail for this test
                batch_logits.append([-5.0, 5.0, -5.0])
            return np.array(batch_logits)

        mock_nli.predict.side_effect = nli_side_effect

        result = self.arbitrator.verify_hallucination("Everything is true.", ["Context"])
        self.assertEqual(result["score"], 1.0, f"Failed Perfect Verification: {result}")
        self.assertEqual(len(result["unsupported"]), 0)


if __name__ == "__main__":
    unittest.main()
