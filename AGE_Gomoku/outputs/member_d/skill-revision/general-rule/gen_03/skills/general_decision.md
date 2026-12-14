---
id: general_decision
title: General decision rule
version: 1.2
triggers: []
priority: 50
---
Compare the available legal moves using the board evidence and choose the move that best serves the current objective; when the objective calls for an open three or fork, prefer any legal move whose simulation shows creates_open_three or creates_fork true over a move that only creates a rush four, using score_after_my_move only to rank among moves that match the objective's threat type.
