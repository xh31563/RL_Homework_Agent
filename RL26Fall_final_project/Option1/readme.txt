样例代码基于传统UCT算法（MCTS+UCB），采用python语言，已按照Botzone多文件上传的格式打包成zip。
MCTS.zip为常规运行方式，每轮运行完后程序会结束，待下一轮开始时重启。
MCTS_keep.zip为Botzone长时运行模型，每轮运行完后程序不会退出，下一轮时能保留历史信息。
本算法性能依赖于最大搜索次数，然而Botzone对程序耗时有严格限制，故常规运行示例将最大搜索次数设为 500 轮，长时运行示例设为 300 轮。在此配置下，算法的性能十分有限，故只作为样例，请同学们探索更高效的算法与实现方式。

注：若程序中途崩溃，可以查看log进行debug。此外，由于算法的随机性与服务器的拥挤程度变化，相同的代码可能会因为超时出现随机崩溃。

Botzone地址：https://www.botzone.org.cn/ 

reference：
[1] https://wiki.botzone.org.cn/index.php?title=Bot
[2] https://github.com/TsrmKumoko/gomoku_mcts

本地测试使用 Python 3。demo.py 仅使用标准库，两个 MCTS 示例需要 numpy 和 typing_extensions。
