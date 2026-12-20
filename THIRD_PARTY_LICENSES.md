# Third-Party Licenses and Notices

Planeta TTS Studio 자체 코드는 [MIT License](LICENSE)로 배포됩니다.  
이 프로젝트가 사용하거나 최초 실행 시 사용자의 PC로 직접 다운로드하는 주요 오픈소스 구성 요소의 라이선스 고지입니다.

> **목소리 권리 안내**: 아래 소프트웨어·모델 라이선스가 상용 사용을 허용하더라도, 타인의 목소리를 동의 없이 학습·복제해 방송 또는 상업적으로 사용하는 것은 퍼블리시티권·초상/음성권·부정경쟁방지법 등 별도 법령의 제한을 받을 수 있습니다. 반드시 본인 목소리 또는 명시적 동의를 받은 목소리만 사용하세요.

---

## 1. AI 음성 엔진 및 사전학습 모델 (최초 실행 시 사용자 PC가 직접 다운로드)

이 항목들은 배포 ZIP에 포함되지 않으며, `시작하기.bat` 실행 시 Hugging Face 공식 배포본에서 내려받아 로컬에서 실행합니다.

| 구성 요소 | 저작권자 / 출처 | 라이선스 |
| --- | --- | --- |
| **GPT-SoVITS** (`RVC-Boss/GPT-SoVITS`, v2Pro 가중치 포함) | Copyright (c) 2024 RVC-Boss | MIT |
| **chinese-roberta-wwm-ext-large** | Joint Laboratory of HIT and iFLYTEK Research (HFL) | Apache-2.0 |
| **chinese-hubert-base** | TencentGameMate / Speech Pretrain Team | MIT |
| **ERes2NetV2** (`3D-Speaker`) | Alibaba / ModelScope 3D-Speaker Team | Apache-2.0 |

---

## 2. 번들 및 런타임 도구

| 구성 요소 | 포함 여부 | 출처 | 라이선스 |
| --- | --- | --- | --- |
| **uv** (`tools/uv.exe`) | 배포 ZIP 포함 | Astral Software Inc. (`astral-sh/uv`) | Apache-2.0 OR MIT |
| **7-Zip (`7zr.exe`)** | 최초 실행 시 다운로드 | Igor Pavlov (`7-zip.org`) | GNU LGPL (with unRAR restriction note not applicable to `7zr.exe`) |
| **FFmpeg** (`engine/.../runtime/ffmpeg.exe`) | GPT-SoVITS 패키지에 포함(별도 다운로드) | FFmpeg developers (`--enable-version3`, `--disable-libx264/x265`) | GNU LGPL v3 |

---

## 3. 앱 Python 의존성 (`pyproject.toml` / `uv.lock`)

| 패키지 | 라이선스 |
| --- | --- |
| **fastapi** | MIT |
| **uvicorn** | BSD-3-Clause |
| **sounddevice** (PortAudio) | MIT |
| **soundfile** (`libsndfile`) | BSD-3-Clause (동적 링크 `libsndfile`: GNU LGPL-2.1) |
| **numpy** | BSD-3-Clause |
| **pywebview** | BSD-3-Clause |
| **PyYAML** | MIT |

---

## 4. 주요 라이선스 고지문 요약

### MIT License (GPT-SoVITS, chinese-hubert-base, uv, FastAPI, sounddevice, PyYAML)
```text
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Apache License 2.0 (chinese-roberta-wwm-ext-large, ERes2NetV2, uv)
```text
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

### BSD 3-Clause License (Uvicorn, NumPy, pywebview, soundfile)
```text
Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:
1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.
```

### GNU LGPL (7zr.exe, FFmpeg, libsndfile)
- **FFmpeg** (`LGPL v3`), **7zr.exe** (`LGPL`), **libsndfile** (`LGPL-2.1`)는 배포 시 소스 코드가 아닌 별도 실행 파일/동적 라이브러리 형태로 사용됩니다. 원문 및 소스 코드는 각 공식 배포처에서 확인할 수 있습니다:
  - FFmpeg: https://www.ffmpeg.org/legal.html
  - 7-Zip: https://www.7-zip.org/license.txt
  - libsndfile: https://github.com/libsndfile/libsndfile
