import { useEffect, useMemo, useRef, useState } from 'react'
import { NavLink, Navigate, Route, Routes } from 'react-router-dom'
import './App.css'

const supportModes = [
  { value: 'voice', label: 'Browser Voice Assistant' },
  { value: 'chat', label: 'Chat Only' },
  { value: 'call', label: 'Phone Call' },
]

const emptyCustomer = {
  name: '',
  phone_no: '',
  account_number: '',
  account_status: 'Active',
  current_plan: '',
  plan_expiry: '',
  email: '',
  address: '',
  service_type: 'Prepaid',
  kyc_verified: false,
  data_balance: '0 GB',
  billing_cycle: '',
}

function useLatest(value) {
  const ref = useRef(value)

  useEffect(() => {
    ref.current = value
  }, [value])

  return ref
}

async function apiRequest(path, options = {}) {
  const response = await fetch(path, options)
  const contentType = response.headers.get('content-type') || ''
  const payload = contentType.includes('application/json')
    ? await response.json()
    : await response.text()

  if (!response.ok) {
    const message =
      typeof payload === 'string'
        ? payload
        : payload?.error || payload?.detail || 'Request failed.'
    throw new Error(message)
  }

  return payload
}

function formatDateTime(value) {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

function formatClock(value) {
  if (!value) return '—'
  return new Date(value).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

function pageTitle(mode) {
  if (mode === 'voice') {
    return 'Browser voice and chat are synced in one support case. Use chat for account numbers, images, or documents.'
  }
  if (mode === 'chat') {
    return 'Chat mode is active for typed support and document sharing.'
  }
  return 'Phone call and browser chat are synced. Use chat for account numbers, images, or documents while the call continues.'
}

function AppShell({ children }) {
  return (
    <div className="app-shell">
      <div className="app-bg app-bg-left" />
      <div className="app-bg app-bg-right" />
      <header className="topbar">
        <div>
          <p className="eyebrow">GenericAI Support Console</p>
          <h1 className="topbar-title">React Frontend</h1>
        </div>
        <nav className="topnav" aria-label="Primary">
          <NavLink to="/support" className={({ isActive }) => `topnav-link ${isActive ? 'active' : ''}`}>
            Support
          </NavLink>
          <NavLink to="/customers" className={({ isActive }) => `topnav-link ${isActive ? 'active' : ''}`}>
            Customers
          </NavLink>
          <NavLink to="/agents" className={({ isActive }) => `topnav-link ${isActive ? 'active' : ''}`}>
            Agents
          </NavLink>
          <NavLink to="/history" className={({ isActive }) => `topnav-link ${isActive ? 'active' : ''}`}>
            History
          </NavLink>
          <a className="topnav-link subtle" href="/history/llm" target="_blank" rel="noreferrer">
            LLM Log
          </a>
        </nav>
      </header>
      <main className="page-content">{children}</main>
    </div>
  )
}

function SupportPage() {
  const selectedWorkflowId = useMemo(() => {
    if (typeof window === 'undefined') return ''
    const params = new URLSearchParams(window.location.search)
    return params.get('workflow_id') || params.get('workflow') || ''
  }, [])
  const browserVoiceSupported = useMemo(
    () =>
      typeof window !== 'undefined' &&
      !!navigator.mediaDevices &&
      !!navigator.mediaDevices.getUserMedia &&
      typeof window.MediaRecorder !== 'undefined',
    [],
  )
  const speechSynthesisSupported = useMemo(
    () => typeof window !== 'undefined' && 'speechSynthesis' in window,
    [],
  )

  const [identifier, setIdentifier] = useState('+918431717251')
  const [mode, setMode] = useState('voice')
  const [error, setError] = useState('')
  const [callStatusText, setCallStatusText] = useState('Waiting for Twilio status...')
  const [workspaceMode, setWorkspaceMode] = useState('idle')
  const [stepSubtitle, setStepSubtitle] = useState(
    'Start the browser voice bot, speak naturally, and continue in chat if the customer wants typed help too.',
  )
  const [voiceStreamId, setVoiceStreamId] = useState('')
  const [chatStreamId, setChatStreamId] = useState('')
  const [currentAgent, setCurrentAgent] = useState('Not connected')
  const [voiceStatus, setVoiceStatus] = useState('Connect to begin the browser voice session.')
  const [captionMode, setCaptionMode] = useState('Standby')
  const [subtitleSpeaker, setSubtitleSpeaker] = useState('Subtitle')
  const [subtitleText, setSubtitleText] = useState(
    'Subtitles will appear here while the conversation is happening.',
  )
  const [chatMessages, setChatMessages] = useState([])
  const [activeSessionForm, setActiveSessionForm] = useState(null)
  const [, setVoiceMessages] = useState([])
  const [isConnecting, setIsConnecting] = useState(false)
  const [isListening, setIsListening] = useState(false)
  const [voiceSessionActive, setVoiceSessionActive] = useState(false)
  const [assistantSpeaking, setAssistantSpeaking] = useState(false)
  const [voiceConversationComplete, setVoiceConversationComplete] = useState(false)
  const [chatConversationComplete, setChatConversationComplete] = useState(false)
  const [isTranscribing, setIsTranscribing] = useState(false)
  const [isVoiceReplyPending, setIsVoiceReplyPending] = useState(false)
  const [isChatReplyPending, setIsChatReplyPending] = useState(false)

  const voiceStreamIdRef = useLatest(voiceStreamId)
  const chatStreamIdRef = useLatest(chatStreamId)
  const voiceSessionActiveRef = useLatest(voiceSessionActive)
  const assistantSpeakingRef = useLatest(assistantSpeaking)
  const voiceConversationCompleteRef = useLatest(voiceConversationComplete)
  const isListeningRef = useLatest(isListening)
  const isTranscribingRef = useLatest(isTranscribing)

  const microphoneStreamRef = useRef(null)
  const mediaRecorderRef = useRef(null)
  const mediaRecorderMimeTypeRef = useRef('audio/webm')
  const recordingChunksRef = useRef([])
  const recordingStartedAtRef = useRef(0)
  const speechDetectedRef = useRef(false)
  const lastSoundAtRef = useRef(0)
  const restartTimerRef = useRef(null)
  const voiceMonitorFrameRef = useRef(null)
  const audioContextRef = useRef(null)
  const analyserNodeRef = useRef(null)
  const audioSourceNodeRef = useRef(null)
  const analyserBufferRef = useRef(null)
  const chatWindowRef = useRef(null)
  const shouldStickChatToBottomRef = useRef(true)
  const syncedMessageIdsRef = useRef(new Set())
  const syncedMessageFingerprintsRef = useRef(new Set())

  const voiceCapabilityText = browserVoiceSupported
    ? speechSynthesisSupported
      ? 'Mic capture with backend transcription is available'
      : 'Mic capture is available, spoken replies are limited'
    : 'Browser voice capture is not supported'

  const sessionLabel = chatStreamId || voiceStreamId || 'Idle'
  const voiceButtonLabel = assistantSpeaking
    ? 'Assistant Speaking'
    : isTranscribing
      ? 'Processing Voice'
      : isListening
        ? 'Stop Mic'
        : browserVoiceSupported
          ? 'Start Mic'
          : 'Voice Not Supported'
  const voiceButtonDisabled =
    mode === 'call' ||
    !browserVoiceSupported ||
    !voiceStreamId ||
    voiceConversationComplete ||
    assistantSpeaking ||
    isTranscribing

  function resetWorkspace() {
    setChatMessages([])
    setVoiceMessages([])
    setActiveSessionForm(null)
    syncedMessageIdsRef.current = new Set()
    syncedMessageFingerprintsRef.current = new Set()
    setVoiceStatus('Connect to begin the browser voice session.')
    setCaptionMode('Standby')
    setCurrentAgent('Connecting...')
    setSubtitleSpeaker('Subtitle')
    setSubtitleText('Subtitles will appear here while the conversation is happening.')
    setVoiceConversationComplete(false)
    setChatConversationComplete(false)
    setIsVoiceReplyPending(false)
    setIsChatReplyPending(false)
  }

  function addChannelMessage(channel, message) {
    if (message.sender && message.message) {
      syncedMessageFingerprintsRef.current.add(`${message.sender}|${message.message}`)
    }
    if (channel === 'voice' && message.sender === 'user') {
      setVoiceMessages((previous) => [
        ...previous,
        { id: crypto.randomUUID(), createdAt: new Date().toISOString(), ...message },
      ])
      return
    }
    setChatMessages((previous) => [
      ...previous,
      { id: crypto.randomUUID(), createdAt: new Date().toISOString(), ...message },
    ])
  }

  function updateChatStickiness() {
    const element = chatWindowRef.current
    if (!element) return
    const distanceFromBottom = element.scrollHeight - element.scrollTop - element.clientHeight
    shouldStickChatToBottomRef.current = distanceFromBottom < 72
  }

  function scrollChatToBottom(behavior = 'smooth') {
    const element = chatWindowRef.current
    if (!element) return
    element.scrollTo({ top: element.scrollHeight, behavior })
  }

  function clearRestartTimer() {
    if (restartTimerRef.current) {
      clearTimeout(restartTimerRef.current)
      restartTimerRef.current = null
    }
  }

  function stopVoiceMonitor() {
    if (voiceMonitorFrameRef.current) {
      cancelAnimationFrame(voiceMonitorFrameRef.current)
      voiceMonitorFrameRef.current = null
    }
  }

  function stopMicrophoneStream() {
    if (microphoneStreamRef.current) {
      microphoneStreamRef.current.getTracks().forEach((track) => track.stop())
      microphoneStreamRef.current = null
    }
  }

  function scheduleRestart(delay = 500) {
    clearRestartTimer()
    if (
      !voiceSessionActiveRef.current ||
      assistantSpeakingRef.current ||
      voiceConversationCompleteRef.current ||
      isListeningRef.current ||
      isTranscribingRef.current ||
      !browserVoiceSupported
    ) {
      return
    }
    restartTimerRef.current = setTimeout(() => {
      if (
        voiceSessionActiveRef.current &&
        !assistantSpeakingRef.current &&
        !voiceConversationCompleteRef.current &&
        !isListeningRef.current &&
        !isTranscribingRef.current
      ) {
        void startListening()
      }
    }, delay)
  }

  function getPreferredVoice() {
    if (!speechSynthesisSupported) {
      return null
    }
    const voices = window.speechSynthesis.getVoices()
    return (
      voices.find(
        (voice) =>
          /en/i.test(voice.lang) &&
          /(aria|zira|jenny|samantha|google us english)/i.test(voice.name),
      ) ||
      voices.find((voice) => /en/i.test(voice.lang)) ||
      null
    )
  }

  function getSupportedRecorderMimeType() {
    const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
    return candidates.find((candidate) => window.MediaRecorder.isTypeSupported(candidate)) || ''
  }

  async function requestMicrophoneAccess() {
    if (!browserVoiceSupported) {
      return false
    }

    if (microphoneStreamRef.current && microphoneStreamRef.current.active) {
      return true
    }

    try {
      setVoiceStatus('Requesting microphone access...')
      setCaptionMode('Permission')
      microphoneStreamRef.current = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      })
      setError('')
      return true
    } catch {
      setVoiceStatus('Microphone access was not granted.')
      setCaptionMode('Permission blocked')
      setError('Please allow microphone access for the browser voice bot, then connect again.')
      return false
    }
  }

  async function ensureAudioMonitor() {
    if (!microphoneStreamRef.current) {
      return false
    }

    if (!audioContextRef.current) {
      const AudioContextCtor = window.AudioContext || window.webkitAudioContext
      if (!AudioContextCtor) {
        return false
      }
      audioContextRef.current = new AudioContextCtor()
    }

    if (audioContextRef.current.state === 'suspended') {
      await audioContextRef.current.resume()
    }

    if (!analyserNodeRef.current) {
      analyserNodeRef.current = audioContextRef.current.createAnalyser()
      analyserNodeRef.current.fftSize = 2048
      analyserBufferRef.current = new Uint8Array(analyserNodeRef.current.fftSize)
    }

    if (!audioSourceNodeRef.current) {
      audioSourceNodeRef.current = audioContextRef.current.createMediaStreamSource(
        microphoneStreamRef.current,
      )
      audioSourceNodeRef.current.connect(analyserNodeRef.current)
    }

    return true
  }

  function stopListening(shouldUpload = false) {
    clearRestartTimer()
    stopVoiceMonitor()

    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
      mediaRecorderRef.current.shouldUpload = shouldUpload
      mediaRecorderRef.current.stop()
      return
    }

    setIsListening(false)
  }

  function startVoiceMonitor() {
    stopVoiceMonitor()
    speechDetectedRef.current = false
    lastSoundAtRef.current = 0
    const startedAt = Date.now()

    const tick = () => {
      if (!isListeningRef.current || !analyserNodeRef.current || !analyserBufferRef.current) {
        return
      }

      analyserNodeRef.current.getByteTimeDomainData(analyserBufferRef.current)
      let sumSquares = 0
      for (let i = 0; i < analyserBufferRef.current.length; i += 1) {
        const normalized = (analyserBufferRef.current[i] - 128) / 128
        sumSquares += normalized * normalized
      }
      const rms = Math.sqrt(sumSquares / analyserBufferRef.current.length)
      const now = Date.now()

      if (rms > 0.008) {
        speechDetectedRef.current = true
        lastSoundAtRef.current = now
        setSubtitleSpeaker('Customer')
        setSubtitleText('Listening to the customer...')
        setVoiceStatus('Listening for the customer issue...')
        setCaptionMode('Live voice capture')
      }

      if (speechDetectedRef.current && now - lastSoundAtRef.current > 1800) {
        setVoiceStatus('Processing after the customer finished speaking...')
        setCaptionMode('Processing voice')
        stopListening(true)
        return
      }

      if (!speechDetectedRef.current && now - startedAt > 5000) {
        setVoiceStatus('Still listening. Speak clearly, then press the microphone again to send.')
        setCaptionMode('Live voice capture')
      }

      if (now - recordingStartedAtRef.current > 30000) {
        stopListening(true)
        return
      }

      voiceMonitorFrameRef.current = requestAnimationFrame(tick)
    }

    voiceMonitorFrameRef.current = requestAnimationFrame(tick)
  }

  async function transcribeRecordedAudio(audioBlob) {
    const formData = new FormData()
    formData.append('file', audioBlob, 'browser-voice.webm')
    const payload = await apiRequest('/api/transcribe-browser-audio', {
      method: 'POST',
      body: formData,
    })
    return (payload.text || '').trim()
  }

  async function sendMessageToBackend(message, streamId) {
    return apiRequest('/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ stream_id: streamId, workflow_id: selectedWorkflowId, message }),
    })
  }

  async function speakAssistantReply(text, speakerName) {
    setSubtitleSpeaker(speakerName)
    setSubtitleText(text)

    if (!speechSynthesisSupported || !text) {
      if (voiceSessionActiveRef.current && !voiceConversationCompleteRef.current) {
        setVoiceStatus('Reply ready. Continue speaking or use chat.')
        setCaptionMode('Voice ready')
        scheduleRestart(350)
      }
      return
    }

    setAssistantSpeaking(true)
    setVoiceStatus('Assistant is speaking...')
    setCaptionMode('Assistant subtitle')
    window.speechSynthesis.cancel()

    await new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(text)
      const preferredVoice = getPreferredVoice()
      if (preferredVoice) {
        utterance.voice = preferredVoice
      }
      utterance.rate = 1
      utterance.pitch = 1
      utterance.onend = resolve
      utterance.onerror = resolve
      window.speechSynthesis.speak(utterance)
    })

    setAssistantSpeaking(false)

    if (voiceConversationCompleteRef.current) {
      setVoiceSessionActive(false)
      setVoiceStatus('This issue flow is complete. Continue in chat if follow-up help is needed.')
      setCaptionMode('Completed')
      return
    }

    if (voiceSessionActiveRef.current && browserVoiceSupported) {
      setVoiceStatus('Speak now. The assistant is ready to listen.')
      setCaptionMode('Ready for voice')
      scheduleRestart(350)
      return
    }

    setVoiceStatus('Voice paused. You can continue in chat.')
    setCaptionMode('Waiting')
  }

  async function handleAssistantReply(data, shouldSpeakReply, channel) {
    const replyText = data.text || 'I am sorry, I could not generate a response.'
    const agentName = data.agent || 'GenericAI'

    if (channel === 'voice') {
      setIsVoiceReplyPending(false)
      setVoiceConversationComplete(Boolean(data.conversation_complete))
    } else {
      setIsChatReplyPending(false)
      setChatConversationComplete(Boolean(data.conversation_complete))
    }
    setCurrentAgent(agentName)
    addChannelMessage(channel, { sender: 'agent', message: replyText, agentName })

    setSubtitleSpeaker(agentName)
    setSubtitleText(replyText)

    if (shouldSpeakReply) {
      await speakAssistantReply(replyText, agentName)
      return
    }

    if (data.conversation_complete) {
      setVoiceStatus('Conversation complete. Start a new voice session for follow-up support.')
      setCaptionMode('Completed')
    } else {
      setVoiceStatus('Reply ready. Press the microphone when you want to speak.')
      setCaptionMode('Ready')
    }
  }

  async function toggleVoiceListening() {
    if (isListening) {
      setVoiceSessionActive(true)
      stopListening(true)
      setVoiceStatus('Processing your voice...')
      setCaptionMode('Processing voice')
      return
    }

    if (!voiceStreamId) {
      setError('Connect to the assistant first.')
      return
    }

    setVoiceSessionActive(true)
    setMode('voice')
    await startListening()
  }

  async function sendUserMessage(message, source) {
    const text = message.trim()
    const isVoice = source === 'voice'
    const streamId = isVoice ? voiceStreamIdRef.current : chatStreamIdRef.current
    const isPending = isVoice ? isVoiceReplyPending : isChatReplyPending
    if (!text || !streamId || isPending) {
      return
    }

    setError('')
    addChannelMessage(source, { sender: 'user', message: text })
    setSubtitleSpeaker('Customer')
    setSubtitleText(text)
    setCaptionMode(source === 'voice' ? 'Captured from voice' : 'Sent from chat')

    try {
      if (isVoice) {
        setIsVoiceReplyPending(true)
      } else {
        setIsChatReplyPending(true)
      }
      const data = await sendMessageToBackend(text, streamId)
      await handleAssistantReply(data, isVoice, source)
      await syncSessionForm(chatStreamIdRef.current || streamId)
    } catch (caught) {
      setVoiceStatus('Assistant response failed. Continue in chat or reconnect the session.')
      setCaptionMode('Error')
      setError(caught.message)
    } finally {
      if (isVoice) {
        setIsVoiceReplyPending(false)
      } else {
        setIsChatReplyPending(false)
      }
    }
  }

  async function uploadChatAttachment(file, note = '') {
    if (!file || !chatStreamIdRef.current || isChatReplyPending) {
      return
    }

    setError('')
    const formData = new FormData()
    formData.append('stream_id', chatStreamIdRef.current)
    formData.append('file', file)
    formData.append('note', note)
    formData.append('notify_voice', 'false')

    try {
      setIsChatReplyPending(true)
      const upload = await apiRequest('/api/chat-attachment', {
        method: 'POST',
        body: formData,
      })
      addChannelMessage('chat', {
        sender: 'user',
        message: `Uploaded ${upload.file_name}${note ? `\nNote: ${note}` : ''}${
          upload.image_analysis ? `\nImage read: ${upload.image_analysis}` : ''
        }`,
      })
      if (upload.context_message) {
        syncedMessageFingerprintsRef.current.add(`user|${upload.context_message}`)
      }
      await handleAssistantReply(upload, false, 'chat')
    } catch (caught) {
      setError(caught.message)
    } finally {
      setIsChatReplyPending(false)
    }
  }

  async function syncChatSessionMessages(streamId) {
    if (!streamId) return
    try {
      const rows = await apiRequest(`/api/chat-session/${encodeURIComponent(streamId)}`)
      const newMessages = []
      rows.forEach((row) => {
        const stableId = row.id ? String(row.id) : `${row.timestamp}-${row.sender}-${row.message}`
        const fingerprint = `${row.sender}|${row.message}`
        if (syncedMessageIdsRef.current.has(stableId) || syncedMessageFingerprintsRef.current.has(fingerprint)) {
          return
        }
        const sender = row.sender === 'agent' || row.sender === 'voice_agent' ? 'agent' : 'user'
        syncedMessageIdsRef.current.add(stableId)
        syncedMessageFingerprintsRef.current.add(fingerprint)
        newMessages.push({
          id: `db-${stableId}`,
          createdAt: row.timestamp || new Date().toISOString(),
          sender,
          message: row.message,
          agentName:
            row.sender === 'voice_agent'
              ? 'Phone Voice Bot'
              : row.sender === 'agent'
                ? 'Chat Bot'
                : undefined,
        })
      })
      if (newMessages.length) {
        setChatMessages((previous) => [...previous, ...newMessages])
        const last = newMessages[newMessages.length - 1]
        setSubtitleSpeaker(last.sender === 'agent' ? last.agentName || 'Phone Voice Bot' : 'Customer')
        setSubtitleText(last.message)
      }
    } catch {
      // Keep polling quiet; call status already surfaces connection issues.
    }
  }

  async function syncSessionForm(streamId) {
    if (!streamId) return
    try {
      const phoneQuery = identifier.trim() ? `?phone_no=${encodeURIComponent(identifier.trim())}` : ''
      const payload = await apiRequest(`/api/session-form/${encodeURIComponent(streamId)}${phoneQuery}`)
      setActiveSessionForm(payload.form || null)
      if (payload.form) {
        setVoiceStatus('A form is ready in chat. Fill it here while the call stays connected.')
        setCaptionMode('Chat form ready')
      }
    } catch {
      // Keep polling quiet; the chat/session polling will continue.
    }
  }

  async function submitSessionForm(form, values) {
    if (!form?.id) return
    const submitStreamId = form.stream_id || chatStreamIdRef.current
    try {
      setIsChatReplyPending(true)
      const payload = await apiRequest(
        `/api/session-form/${encodeURIComponent(submitStreamId)}/submit?form_id=${encodeURIComponent(form.id)}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ workflow_id: selectedWorkflowId, data: values }),
        },
      )
      setActiveSessionForm(null)
      addChannelMessage('chat', {
        sender: 'agent',
        message: payload.text || 'I have received your form.',
        agentName: payload.agent || 'Voice Bot',
      })
      setVoiceStatus('Form submitted. The phone bot will acknowledge it on the call.')
      setCaptionMode('Form submitted')
    } catch (caught) {
      setError(caught.message)
    } finally {
      setIsChatReplyPending(false)
    }
  }

  async function startListening() {
    if (
      !browserVoiceSupported ||
      !voiceStreamIdRef.current ||
      assistantSpeakingRef.current ||
      voiceConversationCompleteRef.current ||
      isTranscribingRef.current ||
      isListeningRef.current
    ) {
      return
    }

    const micReady = await requestMicrophoneAccess()
    if (!micReady) {
      setVoiceSessionActive(false)
      return
    }

    const monitorReady = await ensureAudioMonitor()
    if (!monitorReady) {
      setVoiceStatus('Audio monitoring is not available in this browser.')
      setCaptionMode('Chat fallback')
      setError('This browser cannot process live microphone audio for the voice bot.')
      return
    }

    setError('')
    window.speechSynthesis.cancel()
    mediaRecorderMimeTypeRef.current = getSupportedRecorderMimeType() || 'audio/webm'
    recordingChunksRef.current = []
    recordingStartedAtRef.current = Date.now()
    speechDetectedRef.current = false
    lastSoundAtRef.current = 0

    try {
      mediaRecorderRef.current = mediaRecorderMimeTypeRef.current
        ? new MediaRecorder(microphoneStreamRef.current, {
            mimeType: mediaRecorderMimeTypeRef.current,
          })
        : new MediaRecorder(microphoneStreamRef.current)
    } catch {
      setVoiceStatus('The browser could not start microphone recording.')
      setCaptionMode('Voice unavailable')
      setError('This browser could not start audio recording for the voice bot.')
      return
    }

    mediaRecorderRef.current.shouldUpload = true
    mediaRecorderRef.current.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) {
        recordingChunksRef.current.push(event.data)
      }
    }

    mediaRecorderRef.current.onstop = async () => {
      setIsListening(false)
      stopVoiceMonitor()

      if (!mediaRecorderRef.current?.shouldUpload) {
        setVoiceStatus('Voice paused. Continue in chat or start listening again.')
        setCaptionMode('Paused')
        return
      }

      const audioBlob = new Blob(recordingChunksRef.current, {
        type: mediaRecorderMimeTypeRef.current || 'audio/webm',
      })
      recordingChunksRef.current = []

      if (audioBlob.size < 500) {
        setVoiceStatus('The recording was too short. Hold the mic a little longer and try again.')
        setCaptionMode('Waiting')
        if (voiceSessionActiveRef.current) {
          scheduleRestart(500)
        }
        return
      }

      setIsTranscribing(true)
      setVoiceStatus('Transcribing your voice...')
      setCaptionMode('Processing voice')
      setSubtitleSpeaker('Customer')
      setSubtitleText('Processing your speech...')

      try {
        const transcript = await transcribeRecordedAudio(audioBlob)
        if (!transcript) {
          setVoiceStatus('I received the audio, but transcription returned no words. Please try again a little closer to the mic.')
          setCaptionMode('Waiting')
          setError('Audio was captured, but no words came back from transcription. Check microphone input selection and try speaking closer to the mic.')
          if (voiceSessionActiveRef.current) {
            scheduleRestart(600)
          }
          return
        }

        await sendUserMessage(transcript, 'voice')
      } catch (caught) {
        setVoiceStatus('Voice transcription failed. Continue in chat or try again.')
        setCaptionMode('Voice fallback')
        setError(caught.message)
      } finally {
        setIsTranscribing(false)
      }
    }

    try {
      mediaRecorderRef.current.start(250)
      setIsListening(true)
      setVoiceStatus('Listening for the customer issue...')
      setCaptionMode('Live voice capture')
      setSubtitleSpeaker('Customer')
      setSubtitleText('Listening for the customer...')
      startVoiceMonitor()
    } catch {
      setIsListening(false)
      setVoiceStatus('The browser could not start microphone capture.')
      setCaptionMode('Voice unavailable')
      setError('The browser could not begin recording. Please try again.')
    }
  }

  async function ensureCallModeReady() {
    try {
      const status = await apiRequest('/api/callback-health')
      if (!status.ready) {
        const hint = status.configured_url
          ? `Configured URL: ${status.configured_url}`
          : 'No public callback URL is configured.'
        setError(
          `Phone Call mode is offline because the public callback tunnel is not running. Start ngrok, then refresh this page. ${hint}`,
        )
        return false
      }
      setError('')
      return true
    } catch {
      setError(
        'Phone Call mode is offline because callback health could not be verified. Start ngrok, then refresh this page.',
      )
      return false
    }
  }

  function describeCallStatus(status) {
    if (!status) return 'Waiting for Twilio status...'
    if (status.status === 'pending') return 'Waiting for Twilio to report call status...'
    if (status.status === 'queued') return 'Call queued. Twilio is preparing the callback...'
    if (status.status === 'failed') {
      const sip = status.sip_response_code ? ` SIP ${status.sip_response_code}.` : ''
      return `Call failed.${sip} Please check Twilio geo permissions, trial verification, and destination carrier acceptance.`
    }
    if (status.status === 'completed') {
      const duration = status.duration ? ` Duration: ${status.duration}s.` : ''
      return `Call completed.${duration}`
    }
    if (status.status === 'ringing') return 'Phone is ringing now...'
    if (status.status === 'initiated') return 'Twilio accepted the request and is starting the call...'
    if (status.status === 'answered') return 'Call answered. Connecting audio stream...'
    return `Call status: ${status.status}`
  }

  async function pollCallStatus(callSid) {
    if (!callSid) {
      return
    }

    for (let attempt = 0; attempt < 40; attempt += 1) {
      try {
        const status = await apiRequest(`/call-status/${encodeURIComponent(callSid)}`)
        setCallStatusText(describeCallStatus(status))
        if (['failed', 'completed', 'busy', 'no-answer', 'canceled'].includes(status.status)) {
          return
        }
      } catch {
        setCallStatusText('Waiting for Twilio status...')
      }
      await new Promise((resolve) => setTimeout(resolve, 2000))
    }
  }

  async function connectSession() {
    if (!identifier.trim()) {
      setError('Please enter a phone number or email before connecting.')
      return
    }

    if (mode === 'call' && identifier.includes('@')) {
      setError('Phone Call mode needs a phone number. Use Browser Voice Assistant or Chat Only for email-based support.')
      return
    }

    setError('')
    clearRestartTimer()
    window.speechSynthesis.cancel()
    stopListening(false)
    setVoiceStreamId('')
    setChatStreamId('')
    setVoiceSessionActive(false)
    setAssistantSpeaking(false)
    setIsTranscribing(false)
    setCurrentAgent('Connecting...')
    setIsConnecting(true)

    try {
      if (mode === 'call') {
        const ready = await ensureCallModeReady()
        if (!ready) {
          return
        }

        const formData = new FormData()
        formData.append('identifier', identifier)
        formData.append('phone_no', identifier)
        if (selectedWorkflowId) {
          formData.append('workflow_id', selectedWorkflowId)
        }
        const payload = await apiRequest('/request-callback', { method: 'POST', body: formData })

        resetWorkspace()
        setWorkspaceMode('support')
        setStepSubtitle(pageTitle('call'))
        setCurrentAgent('Twilio Voice')
        setVoiceStreamId('')
        setChatStreamId(payload.chat_stream_id || '')
        setVoiceSessionActive(false)
        setCallStatusText('Callback initiated. Twilio is preparing the call.')
        void pollCallStatus(payload.call_sid)
        return
      }

      const formData = new FormData()
      formData.append('identifier', identifier)
      formData.append('phone_no', identifier)
      if (selectedWorkflowId) {
        formData.append('workflow_id', selectedWorkflowId)
      }
      const payload = await apiRequest('/request-chat', { method: 'POST', body: formData })

      setVoiceStreamId(payload.stream_id)
      setChatStreamId(payload.stream_id)
      setWorkspaceMode('support')
      setVoiceSessionActive(mode === 'voice')
      resetWorkspace()
      setStepSubtitle(pageTitle(mode))

      if (mode === 'voice' && browserVoiceSupported) {
        const micReady = await requestMicrophoneAccess()
        if (!micReady) {
          setVoiceSessionActive(false)
        }
      }

      if (mode === 'voice' && !browserVoiceSupported) {
        setVoiceSessionActive(false)
        setVoiceStatus('Voice input is unavailable in this browser. Continue with chat.')
        setCaptionMode('Chat fallback')
        setError('This browser does not support live microphone capture for the voice bot. The chatbot fallback is ready.')
      }

      const initData = await apiRequest('/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ stream_id: payload.stream_id, workflow_id: selectedWorkflowId, message: 'INIT' }),
      })
      await handleAssistantReply(initData, mode === 'voice', 'voice')
    } catch (caught) {
      setError(caught.message)
      setWorkspaceMode('idle')
    } finally {
      setIsConnecting(false)
    }
  }

  useEffect(() => {
    return () => {
      window.speechSynthesis.cancel()
      stopListening(false)
      stopMicrophoneStream()
      if (audioSourceNodeRef.current) {
        audioSourceNodeRef.current.disconnect()
      }
      if (analyserNodeRef.current) {
        analyserNodeRef.current.disconnect()
      }
      if (audioContextRef.current) {
        void audioContextRef.current.close()
      }
    }
  }, [])

  useEffect(() => {
    if (mode === 'call') {
      void ensureCallModeReady()
    }
  }, [mode])

  useEffect(() => {
    if (!chatStreamId || workspaceMode !== 'support') {
      return undefined
    }
    void syncChatSessionMessages(chatStreamId)
    void syncSessionForm(chatStreamId)
    const timer = window.setInterval(() => {
      void syncChatSessionMessages(chatStreamId)
      void syncSessionForm(chatStreamId)
    }, 1200)
    return () => window.clearInterval(timer)
  }, [chatStreamId, workspaceMode, identifier])

  useEffect(() => {
    if (!chatMessages.length || !shouldStickChatToBottomRef.current) {
      return
    }
    const behavior = chatMessages.length <= 2 ? 'auto' : 'smooth'
    requestAnimationFrame(() => scrollChatToBottom(behavior))
  }, [chatMessages, isChatReplyPending])

  return (
    <div className="stack-24">
      <section className="hero-panel">
        <div>
          <p className="eyebrow">Browser Voice and Chat</p>
          <h2 className="section-title">Support Workspace</h2>
          <p className="section-copy">{stepSubtitle}</p>
        </div>
        <div className="metric-grid">
          <div className="metric-card">
            <span className="metric-label">Voice</span>
            <strong>{voiceCapabilityText}</strong>
          </div>
          <div className="metric-card">
            <span className="metric-label">Assistant</span>
            <strong>{currentAgent}</strong>
          </div>
          <div className="metric-card">
            <span className="metric-label">Session</span>
            <strong>{sessionLabel}</strong>
          </div>
        </div>
      </section>

      <section className="panel controls-panel">
        <div className="field grow">
          <label htmlFor="identifier">Phone Number or Email</label>
          <input
            id="identifier"
            value={identifier}
            onChange={(event) => setIdentifier(event.target.value)}
            placeholder="+1234567890 or john@example.com"
          />
        </div>
        <div className="field field-compact">
          <label htmlFor="mode">Interaction Mode</label>
          <select id="mode" value={mode} onChange={(event) => setMode(event.target.value)}>
            {supportModes.map((supportMode) => (
              <option key={supportMode.value} value={supportMode.value}>
                {supportMode.label}
              </option>
            ))}
          </select>
        </div>
        <button className="primary-button" type="button" onClick={connectSession} disabled={isConnecting}>
          {isConnecting ? 'Connecting...' : 'Connect to AI Agent'}
        </button>
      </section>

      {error ? <div className="error-banner">{error}</div> : null}

      {mode === 'call' && workspaceMode === 'support' ? (
        <section className="panel call-panel">
          <div>
            <h3 className="section-title">Phone Callback Status</h3>
            <p className="section-copy">Use this when you want Twilio to call the customer directly.</p>
          </div>
          <div className="status-strip">{callStatusText}</div>
        </section>
      ) : null}

      {workspaceMode === 'support' ? (
        <section className="support-grid">
          <div className="panel voice-panel">
            <div className="voice-header">
              <div>
                <h3 className="section-title">Browser Voice Assistant</h3>
                <p className="section-copy">
                  {mode === 'call'
                    ? 'The phone call is live through Twilio. Use chat below for account numbers, images, and documents.'
                    : 'Press the microphone to start or stop voice capture. Chat stays synced with the same case.'}
                </p>
              </div>
            </div>

            <div className="voice-meta-grid">
              <div className="metric-card large">
                <span className="metric-label">Voice Status</span>
                <strong>{voiceStatus}</strong>
              </div>
              <div className="metric-card compact">
                <span className="metric-label">Subtitle Mode</span>
                <strong>{captionMode}</strong>
              </div>
            </div>

            <div className={`voice-stage ${assistantSpeaking ? 'speaking' : isListening ? 'listening' : 'idle'}`}>
              <div className="voice-stage-body">
                <button
                  className="voice-core"
                  type="button"
                  onClick={() => void toggleVoiceListening()}
                  disabled={voiceButtonDisabled}
                  aria-label={voiceButtonLabel}
                  title={voiceButtonLabel}
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path
                      d="M12 2a3 3 0 0 0-3 3v7a3 3 0 1 0 6 0V5a3 3 0 0 0-3-3Z"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                    <path
                      d="M19 10v2a7 7 0 0 1-14 0v-2m7 9v3m-4 0h8"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="1.8"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
                <h4>Talk to GenericAI</h4>
                <p>
                  {mode === 'call'
                    ? 'Continue speaking on the phone. The chat panel can support the same conversation.'
                    : 'Press the microphone, speak, then press it again to send. Chat can support the same conversation.'}
                </p>
              </div>
              <div className="subtitle-strip">
                <span>{subtitleSpeaker}</span>
                <p>{subtitleText}</p>
              </div>
            </div>
          </div>

          <div className="panel chat-panel">
            <div>
              <h3 className="section-title">Chatbot Fallback</h3>
              <p className="section-copy">
                Send account numbers, text details, images, or documents for the same support case.
              </p>
            </div>
            <div className="chat-window" ref={chatWindowRef} onScroll={updateChatStickiness}>
              {chatMessages.length === 0 && !activeSessionForm ? (
                <div className="empty-chat">Messages will appear here as soon as the assistant starts talking.</div>
              ) : (
                <>
                  {chatMessages.map((message) => (
                    <div key={message.id} className={`chat-row ${message.sender}`}>
                      {message.sender === 'agent' ? <ChatBotAvatar /> : null}
                      <div className={`chat-bubble ${message.sender}`}>
                        {message.sender === 'agent' ? (
                          <span className="bubble-label">{message.agentName}</span>
                        ) : (
                          <span className="bubble-label user-label">You</span>
                        )}
                        <div>{message.message}</div>
                        <div className={`bubble-time ${message.sender}`}>{formatClock(message.createdAt)}</div>
                      </div>
                    </div>
                  ))}
                  {activeSessionForm ? (
                    <div className="chat-row agent">
                      <ChatBotAvatar />
                      <SessionFormCard
                        form={activeSessionForm}
                        pending={isChatReplyPending}
                        onSubmit={(values) => void submitSessionForm(activeSessionForm, values)}
                      />
                    </div>
                  ) : null}
                  {isChatReplyPending ? (
                    <div className="chat-row agent">
                      <ChatBotAvatar />
                      <div className="chat-bubble agent typing-bubble" aria-live="polite">
                        <span className="bubble-label">{currentAgent === 'Connecting...' ? 'Assistant' : currentAgent}</span>
                        <div className="typing-dots" aria-hidden="true">
                          <span />
                          <span />
                          <span />
                        </div>
                      </div>
                    </div>
                  ) : null}
                </>
              )}
            </div>
            <div className="chat-compose">
              <ChatComposer
                onSend={(text) => void sendUserMessage(text, 'chat')}
                onUpload={(file, note) => void uploadChatAttachment(file, note)}
                disabled={!chatStreamId || isConnecting}
                pending={isChatReplyPending}
              />
            </div>
          </div>
        </section>
      ) : null}
    </div>
  )
}

function ChatBotAvatar() {
  return (
    <div className="chat-avatar" aria-hidden="true">
      <svg viewBox="0 0 48 48">
        <circle cx="24" cy="24" r="24" fill="#d71920" />
        <rect x="12" y="14" width="24" height="18" rx="8" fill="#ffffff" />
        <rect x="16" y="18" width="16" height="10" rx="5" fill="#d71920" />
        <circle cx="20" cy="23" r="1.8" fill="#ffffff" />
        <circle cx="28" cy="23" r="1.8" fill="#ffffff" />
        <path d="M20.5 27.5h7a3.5 3.5 0 0 1-7 0Z" fill="#ffffff" />
        <path d="M15 18.5v9" stroke="#ffffff" strokeWidth="2.2" strokeLinecap="round" />
        <path d="M33 18.5v9" stroke="#ffffff" strokeWidth="2.2" strokeLinecap="round" />
        <path d="M24 10v4" stroke="#ffffff" strokeWidth="2.2" strokeLinecap="round" />
        <circle cx="24" cy="8.5" r="2.3" fill="#ffffff" />
        <path d="M23 32h2v5l4-3.2" fill="#ffffff" />
      </svg>
    </div>
  )
}

function SessionFormCard({ form, pending, onSubmit }) {
  const [values, setValues] = useState({})
  const [error, setError] = useState('')
  const fields = Array.isArray(form?.fields) ? form.fields : []

  function updateField(name, value) {
    setValues((previous) => ({ ...previous, [name]: value }))
    setError('')
  }

  function submit() {
    const missing = fields.filter((field) => field.required && !String(values[field.name] || '').trim())
    if (missing.length) {
      setError('Please fill all required fields.')
      return
    }
    onSubmit(values)
  }

  return (
    <div className="session-form-card">
      <span className="bubble-label">{form?.title || 'Support Form'}</span>
      <div className="session-form-grid">
        {fields.map((field) => {
          const name = field.name || field.label
          const label = `${field.label || name}${field.required ? ' *' : ''}`
          return (
            <label key={name} className="session-form-field">
              <span>{label}</span>
              {field.type === 'textarea' ? (
                <textarea
                  value={values[name] || ''}
                  disabled={pending}
                  onChange={(event) => updateField(name, event.target.value)}
                />
              ) : (
                <input
                  type={field.type || 'text'}
                  value={values[name] || ''}
                  disabled={pending}
                  onChange={(event) => updateField(name, event.target.value)}
                />
              )}
            </label>
          )
        })}
      </div>
      {error ? <p className="session-form-error">{error}</p> : null}
      <button type="button" className="primary-button session-form-submit" disabled={pending} onClick={submit}>
        {pending ? 'Submitting...' : 'Submit Form'}
      </button>
    </div>
  )
}

function ChatComposer({ onSend, onUpload, disabled, pending }) {
  const [text, setText] = useState('')
  const [selectedFile, setSelectedFile] = useState(null)
  const [fileNote, setFileNote] = useState('')

  function sendText() {
    const trimmed = text.trim()
    if (!trimmed) return
    setText('')
    onSend(trimmed)
  }

  function sendFile() {
    if (!selectedFile || !onUpload) return
    const note = fileNote.trim()
    setSelectedFile(null)
    setFileNote('')
    onUpload(selectedFile, note)
  }

  return (
    <div className="composer-stack">
      <div className="composer-row">
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={pending ? 'Assistant is replying...' : 'Type account number or support details...'}
          disabled={disabled || pending}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              sendText()
            }
          }}
        />
        <button
          type="button"
          className="primary-button"
          disabled={disabled || pending || !text.trim()}
          onClick={sendText}
        >
          {pending ? 'Sending...' : 'Send'}
        </button>
      </div>
      <div className="attachment-row">
        <label className="file-picker">
          <input
            type="file"
            accept="image/*,.pdf,.doc,.docx"
            disabled={disabled || pending}
            onChange={(event) => setSelectedFile(event.target.files?.[0] || null)}
          />
          Choose File
        </label>
        <input
          value={fileNote}
          onChange={(event) => setFileNote(event.target.value)}
          placeholder={selectedFile ? selectedFile.name : 'Optional note for uploaded image/document'}
          disabled={disabled || pending || !selectedFile}
        />
        <button
          type="button"
          className="ghost-button"
          disabled={disabled || pending || !selectedFile}
          onClick={sendFile}
        >
          Upload
        </button>
      </div>
    </div>
  )
}

function CustomersPage() {
  const [customers, setCustomers] = useState([])
  const [databaseSnapshot, setDatabaseSnapshot] = useState({
    support_requests: [],
    faq: [],
    chat_messages: [],
  })
  const [selectedCustomer, setSelectedCustomer] = useState(null)
  const [isModalOpen, setIsModalOpen] = useState(false)
  const [editingCustomerId, setEditingCustomerId] = useState(null)
  const [form, setForm] = useState(emptyCustomer)
  const [error, setError] = useState('')
  const [isSaving, setIsSaving] = useState(false)

  async function loadCustomers() {
    try {
      const [customerData, databaseData] = await Promise.all([
        apiRequest('/api/customers'),
        apiRequest('/api/database'),
      ])
      setCustomers(customerData)
      setDatabaseSnapshot(databaseData)
      if (customerData.length && !selectedCustomer) {
        setSelectedCustomer(customerData[0])
      }
    } catch (caught) {
      setError(caught.message)
    }
  }

  useEffect(() => {
    void loadCustomers()
  }, [])

  function openModal(customer = null) {
    if (customer) {
      setEditingCustomerId(customer.id)
      setForm({
        name: customer.name || '',
        phone_no: customer.phone_no || '',
        account_number: customer.account_number || '',
        account_status: customer.account_status || 'Active',
        current_plan: customer.current_plan || '',
        plan_expiry: customer.plan_expiry || '',
        email: customer.email || '',
        address: customer.address || '',
        service_type: customer.service_type || 'Prepaid',
        kyc_verified: Boolean(customer.kyc_verified),
        data_balance: customer.data_balance || '0 GB',
        billing_cycle: customer.billing_cycle || '',
      })
    } else {
      setEditingCustomerId(null)
      setForm(emptyCustomer)
    }
    setIsModalOpen(true)
  }

  async function submitCustomer(event) {
    event.preventDefault()
    setIsSaving(true)
    setError('')

    try {
      const payload = JSON.stringify(form)
      if (editingCustomerId) {
        await apiRequest(`/api/customers/${editingCustomerId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
        })
      } else {
        await apiRequest('/api/customers', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
        })
      }
      setIsModalOpen(false)
      await loadCustomers()
    } catch (caught) {
      setError(caught.message)
    } finally {
      setIsSaving(false)
    }
  }

  async function deleteCustomer(customerId) {
    if (!window.confirm('Delete this customer record?')) {
      return
    }
    try {
      await apiRequest(`/api/customers/${customerId}`, { method: 'DELETE' })
      if (selectedCustomer?.id === customerId) {
        setSelectedCustomer(null)
      }
      await loadCustomers()
    } catch (caught) {
      setError(caught.message)
    }
  }

  return (
    <div className="stack-24">
      <section className="hero-panel">
        <div>
          <p className="eyebrow">Customer Data</p>
          <h2 className="section-title">Customer Management</h2>
          <p className="section-copy">Manage customer profiles, account metadata, support requests, and message logs.</p>
        </div>
        <button type="button" className="primary-button" onClick={() => openModal()}>
          Add Customer
        </button>
      </section>

      {error ? <div className="error-banner">{error}</div> : null}

      <section className="data-grid">
        <div className="panel table-panel">
          <div className="panel-header">
            <h3 className="section-title">Customers</h3>
            <span className="pill">{customers.length} records</span>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Phone</th>
                  <th>Account</th>
                  <th>Status</th>
                  <th>Plan</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {customers.map((customer) => (
                  <tr key={customer.id} onClick={() => setSelectedCustomer(customer)}>
                    <td>{customer.name}</td>
                    <td>{customer.phone_no}</td>
                    <td>{customer.account_number}</td>
                    <td>{customer.account_status}</td>
                    <td>{customer.current_plan}</td>
                    <td className="actions-cell">
                      <button type="button" className="table-action" onClick={(event) => { event.stopPropagation(); openModal(customer) }}>
                        Edit
                      </button>
                      <button type="button" className="table-action danger" onClick={(event) => { event.stopPropagation(); void deleteCustomer(customer.id) }}>
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="panel detail-panel">
          <div className="panel-header">
            <h3 className="section-title">Selected Profile</h3>
            <span className="pill muted">{selectedCustomer ? selectedCustomer.service_type : '—'}</span>
          </div>
          {selectedCustomer ? (
            <div className="detail-list">
              <DetailRow label="Name" value={selectedCustomer.name} />
              <DetailRow label="Phone" value={selectedCustomer.phone_no} />
              <DetailRow label="Email" value={selectedCustomer.email || '—'} />
              <DetailRow label="Address" value={selectedCustomer.address || '—'} />
              <DetailRow label="Account Number" value={selectedCustomer.account_number} />
              <DetailRow label="Plan" value={selectedCustomer.current_plan} />
              <DetailRow label="Expiry" value={selectedCustomer.plan_expiry} />
              <DetailRow label="Data Balance" value={selectedCustomer.data_balance || '—'} />
              <DetailRow label="Billing Cycle" value={selectedCustomer.billing_cycle || '—'} />
              <DetailRow label="KYC" value={selectedCustomer.kyc_verified ? 'Verified' : 'Pending'} />
            </div>
          ) : (
            <div className="empty-card">Select a customer row to inspect the full profile.</div>
          )}
        </div>
      </section>

      <section className="stack-24">
        <TableSection
          title="Support Requests"
          rows={databaseSnapshot.support_requests || []}
          columns={['id', 'name', 'phone_no', 'issue_type', 'status', 'created_at']}
        />
        <TableSection
          title="FAQ Knowledge Base"
          rows={databaseSnapshot.faq || []}
          columns={['issue', 'solution']}
        />
        <TableSection
          title="Chat Messages"
          rows={databaseSnapshot.chat_messages || []}
          columns={['stream_id', 'phone_no', 'sender', 'message', 'timestamp']}
        />
      </section>

      {isModalOpen ? (
        <div className="modal-backdrop" role="presentation" onClick={() => setIsModalOpen(false)}>
          <div className="modal-card" role="dialog" aria-modal="true" onClick={(event) => event.stopPropagation()}>
            <div className="panel-header">
              <h3 className="section-title">{editingCustomerId ? 'Edit Customer' : 'Add Customer'}</h3>
              <button type="button" className="table-action" onClick={() => setIsModalOpen(false)}>
                Close
              </button>
            </div>
            <form className="form-grid" onSubmit={submitCustomer}>
              <FormField label="Full Name">
                <input value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} required />
              </FormField>
              <FormField label="Phone Number">
                <input value={form.phone_no} onChange={(event) => setForm({ ...form, phone_no: event.target.value })} required />
              </FormField>
              <FormField label="Email">
                <input value={form.email} onChange={(event) => setForm({ ...form, email: event.target.value })} />
              </FormField>
              <FormField label="Address">
                <input value={form.address} onChange={(event) => setForm({ ...form, address: event.target.value })} />
              </FormField>
              <FormField label="Account Number">
                <input value={form.account_number} onChange={(event) => setForm({ ...form, account_number: event.target.value })} required />
              </FormField>
              <FormField label="Account Status">
                <select value={form.account_status} onChange={(event) => setForm({ ...form, account_status: event.target.value })}>
                  <option>Active</option>
                  <option>Inactive</option>
                  <option>Suspended</option>
                </select>
              </FormField>
              <FormField label="Service Type">
                <select value={form.service_type} onChange={(event) => setForm({ ...form, service_type: event.target.value })}>
                  <option>Prepaid</option>
                  <option>Postpaid</option>
                </select>
              </FormField>
              <FormField label="Current Plan">
                <input value={form.current_plan} onChange={(event) => setForm({ ...form, current_plan: event.target.value })} required />
              </FormField>
              <FormField label="Plan Expiry">
                <input value={form.plan_expiry} onChange={(event) => setForm({ ...form, plan_expiry: event.target.value })} required />
              </FormField>
              <FormField label="Data Balance">
                <input value={form.data_balance} onChange={(event) => setForm({ ...form, data_balance: event.target.value })} />
              </FormField>
              <FormField label="Billing Cycle">
                <input value={form.billing_cycle} onChange={(event) => setForm({ ...form, billing_cycle: event.target.value })} />
              </FormField>
              <label className="checkbox-field">
                <input
                  type="checkbox"
                  checked={form.kyc_verified}
                  onChange={(event) => setForm({ ...form, kyc_verified: event.target.checked })}
                />
                <span>KYC Verified</span>
              </label>
              <div className="form-actions">
                <button type="button" className="secondary-button" onClick={() => setIsModalOpen(false)}>
                  Cancel
                </button>
                <button type="submit" className="primary-button" disabled={isSaving}>
                  {isSaving ? 'Saving...' : editingCustomerId ? 'Update Customer' : 'Create Customer'}
                </button>
              </div>
            </form>
          </div>
        </div>
      ) : null}
    </div>
  )
}

function AgentsPage() {
  const [agents, setAgents] = useState({})
  const [error, setError] = useState('')

  useEffect(() => {
    void (async () => {
      try {
        const payload = await apiRequest('/api/agents')
        setAgents(payload)
      } catch (caught) {
        setError(caught.message)
      }
    })()
  }, [])

  const orderedAgents = useMemo(() => {
    const entries = Object.entries(agents)
    const priority = ['supervisor', 'verification', 'technical', 'billing', 'account', 'product', 'order', 'general']
    return entries.sort((a, b) => priority.indexOf(a[0]) - priority.indexOf(b[0]))
  }, [agents])

  return (
    <div className="stack-24">
      <section className="hero-panel">
        <div>
          <p className="eyebrow">Agent Intelligence</p>
          <h2 className="section-title">Workflow and Specialist Roster</h2>
          <p className="section-copy">See how verification, routing, and specialist prompts are organized in the agent graph.</p>
        </div>
      </section>

      {error ? <div className="error-banner">{error}</div> : null}

      <section className="panel">
        <div className="panel-header">
          <h3 className="section-title">Workflow</h3>
          <span className="pill">Browser chat and voice share the same graph</span>
        </div>
        <div className="workflow-list">
          <div className="workflow-step"><span>1</span> Verification Agent validates the user identity.</div>
          <div className="workflow-step"><span>2</span> Supervisor Agent classifies the issue intent.</div>
          <div className="workflow-step"><span>3</span> Specialist Agent responds with the right domain prompt and tools.</div>
          <div className="workflow-step"><span>4</span> The session either waits for the next turn or finishes cleanly.</div>
        </div>
      </section>

      <section className="agent-grid">
        {orderedAgents.map(([id, agent]) => (
          <article key={id} className="panel agent-card">
            <div className="panel-header">
              <div>
                <h3 className="section-title">{agent.name}</h3>
                <p className="section-copy">{agent.type}</p>
              </div>
              <span className={`pill ${id === 'supervisor' ? 'accent' : ''}`}>{id}</span>
            </div>
            <div className="prompt-box">{agent.prompt}</div>
            <div className="tool-list">
              {(agent.tools || []).length ? (
                agent.tools.map((tool) => (
                  <span key={tool} className="tool-chip">
                    {tool}
                  </span>
                ))
              ) : (
                <span className="tool-chip muted">No specific tools</span>
              )}
            </div>
          </article>
        ))}
      </section>
    </div>
  )
}

function HistoryPage() {
  const [sessions, setSessions] = useState([])
  const [selectedSessionId, setSelectedSessionId] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    void (async () => {
      try {
        const history = await apiRequest('/api/history')
        const grouped = history.reduce((accumulator, message) => {
          const existing = accumulator[message.stream_id] || {
            stream_id: message.stream_id,
            phone_no: message.phone_no,
            last_active: message.timestamp,
            messages: [],
          }
          existing.messages.push(message)
          existing.last_active = message.timestamp
          accumulator[message.stream_id] = existing
          return accumulator
        }, {})
        const sorted = Object.values(grouped).sort(
          (left, right) => new Date(right.last_active) - new Date(left.last_active),
        )
        setSessions(sorted)
        if (sorted.length) {
          setSelectedSessionId(sorted[0].stream_id)
        }
      } catch (caught) {
        setError(caught.message)
      }
    })()
  }, [])

  const selectedSession = sessions.find((session) => session.stream_id === selectedSessionId)

  return (
    <div className="history-layout">
      <aside className="panel session-sidebar">
        <div className="panel-header">
          <div>
            <h2 className="section-title">Chat History</h2>
            <p className="section-copy">Review prior customer conversations.</p>
          </div>
        </div>
        {error ? <div className="error-banner compact">{error}</div> : null}
        <div className="session-list">
          {sessions.map((session) => (
            <button
              key={session.stream_id}
              type="button"
              className={`session-card ${selectedSessionId === session.stream_id ? 'active' : ''}`}
              onClick={() => setSelectedSessionId(session.stream_id)}
            >
              <div className="session-meta">
                <strong>{session.phone_no}</strong>
                <span>{formatClock(session.last_active)}</span>
              </div>
              <p>{session.messages.at(-1)?.message}</p>
              <span className="pill muted">{session.messages.length} messages</span>
            </button>
          ))}
        </div>
      </aside>
      <section className="panel history-panel">
        {selectedSession ? (
          <>
            <div className="panel-header">
              <div>
                <h2 className="section-title">{selectedSession.phone_no}</h2>
                <p className="section-copy">Session: {selectedSession.stream_id}</p>
              </div>
            </div>
            <div className="chat-window history-window">
              {selectedSession.messages.map((message, index) => (
                <div key={`${message.stream_id}-${index}`} className={`chat-row ${message.sender}`}>
                  <div className={`chat-bubble ${message.sender}`}>
                    {message.sender === 'agent' ? <span className="bubble-label">Agent</span> : null}
                    <div>{message.message}</div>
                    <div className="bubble-time">{formatDateTime(message.timestamp)}</div>
                  </div>
                </div>
              ))}
            </div>
          </>
        ) : (
          <div className="empty-card">Select a conversation to inspect the full transcript.</div>
        )}
      </section>
    </div>
  )
}

function TableSection({ title, rows, columns }) {
  return (
    <section className="panel table-panel">
      <div className="panel-header">
        <h3 className="section-title">{title}</h3>
        <span className="pill muted">{rows.length} rows</span>
      </div>
      <div className="table-wrap">
        <table className="data-table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th key={column}>{column.replaceAll('_', ' ')}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                {columns.map((column) => (
                  <td key={column}>{String(row[column] ?? '—')}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function DetailRow({ label, value }) {
  return (
    <div className="detail-row">
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

function FormField({ label, children }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  )
}

function App() {
  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<Navigate to="/support" replace />} />
        <Route path="/support" element={<SupportPage />} />
        <Route path="/customers" element={<CustomersPage />} />
        <Route path="/agents" element={<AgentsPage />} />
        <Route path="/history" element={<HistoryPage />} />
      </Routes>
    </AppShell>
  )
}

export default App
