import asyncio
import os
import wave
from dotenv import load_dotenv

load_dotenv(override=True)

from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.frames.frames import TextFrame, TTSAudioRawFrame, StartFrame, EndFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.task import PipelineTask
from pipecat.pipeline.runner import PipelineRunner
from pipecat.processors.frame_processor import FrameProcessor, FrameDirection

class AudioSaver(FrameProcessor):
    def __init__(self, filename):
        super().__init__()
        self.filename = filename
        self.audio_data = bytearray()
        self.sample_rate = 8000
        
    async def process_frame(self, frame, direction):
        if isinstance(frame, TTSAudioRawFrame):
            self.audio_data.extend(frame.audio)
            self.sample_rate = frame.sample_rate
        elif isinstance(frame, EndFrame):
            print(f"Saving {len(self.audio_data)} bytes of audio...")
            with wave.open(self.filename, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(self.sample_rate)
                wf.writeframes(self.audio_data)
        await self.push_frame(frame, direction)

class TextSource(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            await self.push_frame(TextFrame(text="Hi there, welcome to Banking support. How can I help you today?"), direction)
            await self.push_frame(EndFrame(), direction)

async def main():
    tts = DeepgramTTSService(
        api_key=os.getenv("DEEPGRAM_API_KEY"),
        sample_rate=8000,
        encoding="linear16",
        settings=DeepgramTTSService.Settings(voice="aura-2-helena-en")
    )
    saver = AudioSaver("test_tts.wav")
    source = TextSource()
    
    pipeline = Pipeline([source, tts, saver])
    task = PipelineTask(pipeline)
    runner = PipelineRunner()
    await runner.run(task)

if __name__ == "__main__":
    asyncio.run(main())
