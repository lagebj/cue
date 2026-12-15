"""Pure state model; adapters must serialize events and execute returned intent."""
from dataclasses import dataclass
from enum import Enum

class State(str, Enum):
    EMPTY = 'empty'
    READY = 'ready'
    STARTING = 'starting'
    PLAYING = 'playing'
    STOPPING = 'stopping'
    COMPLETE = 'complete'
    ERROR = 'error'

@dataclass
class CueEngine:
    cues: tuple[str, ...] = ()
    index: int = 0
    state: State = State.EMPTY
    generation: int = 0

    def load(self, cues: tuple[str, ...]) -> bool:
        if self.state in (State.STARTING, State.PLAYING, State.STOPPING) or not cues:
            return False
        self.cues = cues
        self.index = 0
        self.generation += 1
        self.state = State.READY
        return True

    def command(self, command: str) -> str | None:
        if command == 'go' and self.state == State.READY:
            self.generation += 1
            self.state = State.STARTING
            return 'play'
        if command == 'stop' and self.state in (State.STARTING, State.PLAYING):
            self.state = State.STOPPING
            return 'stop'
        if self.state == State.READY:
            if command == 'next':
                self.index = min(self.index + 1, len(self.cues) - 1)
            elif command == 'previous':
                self.index = max(0, self.index - 1)
        return None

    def event(self, event: str, generation: int) -> None:
        if generation != self.generation:
            return
        if event == 'error' and self.state in (State.STARTING, State.PLAYING, State.STOPPING):
            self.state = State.ERROR
        elif event == 'started' and self.state == State.STARTING:
            self.state = State.PLAYING
        elif event == 'stopped' and self.state == State.STOPPING:
            self.state = State.READY
        elif event == 'ended' and self.state == State.PLAYING:
            if self.index + 1 == len(self.cues):
                self.state = State.COMPLETE
            else:
                self.index += 1
                self.state = State.READY
