# RLDec

RLDec trains a deep reinforcement learning policy to assign Java classes to microservices. The native implementation, serialization classes and CombSequential configuration live in `rldec/`. The CPU launcher reads an emitted Adapter publication, trains the policy and restores the final checkpoint for one greedy episode. In the full benchmark checkout, `methods/docs/methods/rldec.md` gives the CPU walkthrough and `methods/rldec/requirements-windows.txt` contains its dependency pins. [Apache 2.0 license](LICENSE) · [Source and adaptations](NOTICE.md)
