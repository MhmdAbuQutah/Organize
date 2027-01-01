"""Slow work on background threads, with the answer delivered on the window's thread."""
import queue
import sys
import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot


class Jobs(QObject):
    """Each lane is one thread, so jobs in the same lane run one after another."""
    _deliver = Signal(object)
    busy = Signal(str, int)  # lane, jobs left in it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lanes, self.waiting, self.stopped = {}, {}, False
        self._deliver.connect(self._finish, Qt.ConnectionType.QueuedConnection)

    def run(self, lane, work, done=None, failed=None):
        if lane not in self.lanes:
            self.lanes[lane], self.waiting[lane] = queue.Queue(), 0
            threading.Thread(target=self._loop, args=(lane,), name=lane, daemon=True).start()
        self.waiting[lane] += 1
        self.busy.emit(lane, self.waiting[lane])
        self.lanes[lane].put((work, done, failed))

    def _loop(self, lane):
        while True:
            work, done, failed = self.lanes[lane].get()
            try:
                result, error = work(), None
            except Exception as e:
                if not isinstance(e, OSError):
                    sys.excepthook(type(e), e, e.__traceback__)  # app.py writes it to the error log
                result, error = None, e
            try:
                self._deliver.emit((lane, done, failed, result, error))
            except RuntimeError:
                return  # the program is closing

    @Slot(object)
    def _finish(self, answer):
        lane, done, failed, result, error = answer
        self.waiting[lane] -= 1
        self.busy.emit(lane, self.waiting[lane])
        if self.stopped:
            return
        if error is not None:
            if failed:
                failed(error)
        elif done:
            done(result)

    def idle(self, lane):
        return not self.waiting.get(lane)
