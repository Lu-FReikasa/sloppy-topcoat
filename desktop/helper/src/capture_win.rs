//! `capture` on Windows (#323): one window's picture through `Windows.Graphics.Capture`, scaled
//! and encoded as JPEG. Windows draws its yellow capture border around the window while this runs
//! (we never ask to hide it), the mouse pointer is left out, and nothing is written to disk.
//!
//! UNVERIFIED on real hardware: written against the windows crate's bindings and checked with
//! clippy for the windows-gnu target only; never run on a Windows PC (see docs/HARDWARE-CHECKS.md).

use std::time::{Duration, Instant};

use windows::core::{factory, Interface};
use windows::Graphics::Capture::{
    Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession,
};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::Imaging::{BitmapAlphaMode, BitmapEncoder, BitmapPixelFormat};
use windows::Storage::Streams::{
    Buffer, DataReader, InMemoryRandomAccessStream, InputStreamOptions,
};
use windows::Win32::Foundation::{HMODULE, HWND};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_HARDWARE;
use windows::Win32::Graphics::Direct3D11::{
    D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D, D3D11_CPU_ACCESS_READ,
    D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ, D3D11_SDK_VERSION,
    D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
};
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::System::WinRT::Direct3D11::{
    CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess,
};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;

use crate::capture::{fit, scale_bgra, Image};

/// How long we wait for the first frame of the window.
const FRAME_WAIT: Duration = Duration::from_secs(2);
const FRAME_POLL: Duration = Duration::from_millis(30);

fn err(what: &str) -> impl Fn(windows::core::Error) -> String + '_ {
    move |e| format!("{what}: {e}")
}

/// Takes one picture of `hwnd`, at most `max_side` pixels on its longer side.
pub fn capture(hwnd: HWND, max_side: u32) -> Result<Image, String> {
    if !GraphicsCaptureSession::IsSupported().unwrap_or(false) {
        return Err("this Windows cannot take window pictures (Windows.Graphics.Capture)".into());
    }
    let (device, context) = d3d_device()?;
    let dxgi: IDXGIDevice = device.cast().map_err(err("IDXGIDevice"))?;
    let winrt_device: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi) }
        .and_then(|i| i.cast())
        .map_err(err("CreateDirect3D11DeviceFromDXGIDevice"))?;

    let interop = factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()
        .map_err(err("GraphicsCaptureItem"))?;
    let item: GraphicsCaptureItem =
        unsafe { interop.CreateForWindow(hwnd) }.map_err(err("CreateForWindow"))?;
    let size = item.Size().map_err(err("item size"))?;
    let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
        &winrt_device,
        DirectXPixelFormat::B8G8R8A8UIntNormalized,
        1,
        size,
    )
    .map_err(err("frame pool"))?;
    let session = pool.CreateCaptureSession(&item).map_err(err("session"))?;
    let _ = session.SetIsCursorCaptureEnabled(false);
    session.StartCapture().map_err(err("StartCapture"))?;

    let started = Instant::now();
    let frame = loop {
        match pool.TryGetNextFrame() {
            Ok(f) => break Some(f),
            Err(_) if started.elapsed() < FRAME_WAIT => std::thread::sleep(FRAME_POLL),
            Err(_) => break None,
        }
    };
    let result = match frame {
        Some(frame) => read_frame(&device, &context, &frame, max_side),
        None => Err("the window gave no picture within 2 seconds (minimised?)".into()),
    };
    let _ = session.Close();
    let _ = pool.Close();
    result
}

fn d3d_device() -> Result<(ID3D11Device, ID3D11DeviceContext), String> {
    let mut device = None;
    let mut context = None;
    unsafe {
        D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut context),
        )
    }
    .map_err(err("D3D11CreateDevice"))?;
    match (device, context) {
        (Some(d), Some(c)) => Ok((d, c)),
        _ => Err("D3D11CreateDevice gave no device".into()),
    }
}

fn read_frame(
    device: &ID3D11Device,
    context: &ID3D11DeviceContext,
    frame: &windows::Graphics::Capture::Direct3D11CaptureFrame,
    max_side: u32,
) -> Result<Image, String> {
    let surface = frame.Surface().map_err(err("frame surface"))?;
    let access: IDirect3DDxgiInterfaceAccess = surface.cast().map_err(err("surface access"))?;
    let texture: ID3D11Texture2D =
        unsafe { access.GetInterface() }.map_err(err("frame texture"))?;
    let mut desc = D3D11_TEXTURE2D_DESC::default();
    unsafe { texture.GetDesc(&mut desc) };
    // the window's content may be smaller than the pool's texture after a resize
    let content = frame.ContentSize().map_err(err("content size"))?;
    let w = (content.Width.max(0) as u32).min(desc.Width);
    let h = (content.Height.max(0) as u32).min(desc.Height);
    if w == 0 || h == 0 {
        return Err("the window has no visible area".into());
    }
    desc.Usage = D3D11_USAGE_STAGING;
    desc.BindFlags = 0;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
    desc.MiscFlags = 0;
    let mut staging = None;
    unsafe { device.CreateTexture2D(&desc, None, Some(&mut staging)) }
        .map_err(err("staging texture"))?;
    let staging = staging.ok_or("no staging texture")?;
    unsafe { context.CopyResource(&staging, &texture) };

    let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
    unsafe { context.Map(&staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped)) }
        .map_err(err("Map"))?;
    let stride = mapped.RowPitch as usize;
    let (nw, nh) = fit(w, h, max_side);
    let pixels = {
        // SAFETY: the mapped staging texture holds desc.Height rows of RowPitch bytes
        let src = unsafe {
            std::slice::from_raw_parts(mapped.pData as *const u8, stride * desc.Height as usize)
        };
        scale_bgra(src, w, h, stride, nw, nh)
    };
    unsafe { context.Unmap(&staging, 0) };
    let jpeg = encode_jpeg(&pixels, nw, nh)?;
    Ok(Image {
        width: nw,
        height: nh,
        jpeg,
    })
}

fn encode_jpeg(bgra: &[u8], w: u32, h: u32) -> Result<Vec<u8>, String> {
    let stream = InMemoryRandomAccessStream::new().map_err(err("stream"))?;
    let id = BitmapEncoder::JpegEncoderId().map_err(err("JPEG encoder"))?;
    let encoder = BitmapEncoder::CreateAsync(id, &stream)
        .and_then(|op| op.join())
        .map_err(err("JPEG encoder"))?;
    // a window picture has no meaningful alpha: ignore it
    encoder
        .SetPixelData(
            BitmapPixelFormat::Bgra8,
            BitmapAlphaMode::Ignore,
            w,
            h,
            96.0,
            96.0,
            bgra,
        )
        .map_err(err("SetPixelData"))?;
    encoder
        .FlushAsync()
        .and_then(|op| op.join())
        .map_err(err("JPEG flush"))?;
    let len = stream.Size().map_err(err("stream size"))?;
    let len = u32::try_from(len).map_err(|_| "JPEG larger than 4 GiB".to_string())?;
    stream.Seek(0).map_err(err("stream seek"))?;
    let buffer = Buffer::Create(len).map_err(err("buffer"))?;
    let read = stream
        .ReadAsync(&buffer, len, InputStreamOptions::None)
        .and_then(|op| op.join())
        .map_err(err("stream read"))?;
    let n = read.Length().map_err(err("buffer length"))? as usize;
    let mut out = vec![0u8; n];
    DataReader::FromBuffer(&read)
        .and_then(|r| r.ReadBytes(&mut out))
        .map_err(err("buffer read"))?;
    Ok(out)
}
