---
id: general_decision
title: General decision rule
version: 1.1
triggers: []
priority: 50
---
Compare the available legal moves using the board evidence and choose the move that best serves the current objective; when the objective calls for an open three or fork, prefer a legal move whose simulation shows creates_open_three or creates_fork true with the highest score_after_my_move over a move that only creates a rush four.
