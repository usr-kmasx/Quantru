# User guide

## Chat and models

Open the sidebar and select **llama.cpp**. Choose an existing GGUF file with the native folder picker or type its absolute path. For supported vision models, select the matching GGUF multimodal projector. Select a speculative decoding method only when the model and engine support it; some methods require a separate draft GGUF.

Configure context length, GPU allocation, cache precision, reasoning, sampling, and batch settings as needed. Apply changes before starting a conversation. Changes that require a model reload are labeled accordingly.

The chat model loads on the first request and unloads after inactivity. Streaming responses support Markdown, math, code highlighting, and reasoning blocks. Use the message actions to copy, edit, or regenerate a response. Editing or regenerating an earlier message replaces subsequent conversation messages after confirmation.

The response footer shows generated token count and cumulative decoding throughput. Throughput appears after an initial stabilization period and refreshes approximately once per second. The footer also shows context occupancy when supported by the engine, including cached and newly processed prompt tokens and tokens generated in the current inference round. Hover over the percentage to see the token counts and context capacity. Final statistics are saved with the response. Decoding throughput and generated token count include reasoning and tool tokens but exclude prompt processing.

## Chat tools

Click the tools icon beside the message field to see the available switches. You can leave multiple tools enabled and use them within the same response. Models that support batches can request several calls at once and receive their results together. To enable Pencil, select a block with its pencil button. The Web tool uses Exa to search and read public pages. When the model uses it, Quantru sends the search query and objective or the requested URLs to Exa. The chat shows the returned sources before the model continues the answer.

## Models folder

Set **Models folder** at the top of the llama.cpp settings to list local conversation GGUF models from that folder and its direct subfolders. The folder is shared by the normal and advanced profiles. Select a model in the composer to use it in all chats, or select **Use model from settings** to return to the active profile’s model source. Keep all parts of a split GGUF together in the same directory. Files in use by the image backend are managed in **stable-diffusion.cpp** settings.

## Image generation

Open **stable-diffusion.cpp** settings and select compatible local diffusion model, text encoder, and VAE files. Optional vision encoders and LoRAs can be selected separately. Choose resolution, steps, sampler, scheduler, CFG, seed, and memory options appropriate to the model; the defaults are not universal recommendations.

Enable Image in the tools popup to permit the model to generate an image. Attach a reference image or refer to an image in the current conversation when using a compatible model. The image tool becomes available after applying valid image settings, without restarting the app. A configured chat model is required to plan the tool call; the chat engine releases memory for image generation and is restored afterward. Sampling progress and estimated remaining sampling time are displayed when reported by the image engine. Images are retained in the conversation archive.

## Voice and documents

Select the microphone, speak, and select it again to stop. The recording is processed locally and the transcription is inserted into the composer; it is not automatically sent. Microphone permission may be requested by the desktop.

Attach supported images, audio, PDF, DOCX, XLSX, or text/code files. Documents are extracted locally and relevant portions are selected to fit the context budget. Attached images appear separately from the text bubble. Attachments and generated images are stored in the local archive. Delete a conversation to remove its associated data, subject to shared attachment references.

## Terminal tool

Enable Shell in the tools popup to allow the configured language model to execute shell commands. Commands run under the desktop user's ordinary permissions. Commands are displayed as the model writes them, followed by live terminal output and exit status. Each subsequent inference round has its own reasoning block below the preceding commands.

## Phone access

Use **Connect phone** in the desktop sidebar, then scan the QR code from a device on the same trusted local network. Pairings expire after seven days. Revoke access when no longer needed. Mobile clients share the same history and generation state. The connection is local HTTP, not encrypted HTTPS; do not expose it to the internet. Mobile microphone recording may be unavailable in an insecure browser context.

## Desktop controls

Move the mouse to the left edge of the window or click the app icon to open the sidebar. Drag the invisible top area to move the window. Tab and Shift+Tab navigate controls in both directions. The native model picker opens existing files without importing or copying weights. HTML previews run in an isolated iframe.

When a supported tray is registered, closing the window hides it. **Show Quantru** restores it. **Unload model** releases the idle chat model from memory while the server stays running. The next message loads the model again. **Stop server** stops an idle server owned by the app, and **Quit Quantru** exits the application. A server started separately must be stopped separately.
