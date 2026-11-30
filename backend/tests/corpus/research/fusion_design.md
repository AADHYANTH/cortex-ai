# Hybrid fusion design

The retrieval service fuses the sparse keyword ranking with the dense vector ranking.

Reciprocal rank fusion combines the vector ranking and the keyword ranking with a constant
k equal to 60, so neither ranker dominates the fused order.

The candidate pool holds 40 chunks before fusion, and the fused list is cut to 12 results
before reranking.
