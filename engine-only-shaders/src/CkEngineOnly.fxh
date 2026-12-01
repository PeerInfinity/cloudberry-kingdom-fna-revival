// CkEngineOnly.fxh: a minimal effect set for Cloudberry Kingdom's engine-only mode (boxes, circles, placeholder
// text), written for the cloudberry-kingdom-fna-revival fork. It implements the interface the game's C# reads
// (parameter names, the "Simplest" technique) and nothing of the original art pipeline. Each effect file defines
// CK_MODE and includes this header.
#define CK_MODULATE   0   // texture * vertex colour
#define CK_ALPHA_ONLY 1   // vertex colour * texture alpha
#define CK_DISC       2   // a filled disc in the quad, premultiplied
#define CK_SHELL      3   // a disc shaded toward its rim, premultiplied
#define CK_LIGHT      4   // a disc whose edge sharpness is Fade, premultiplied
#define CK_CHANNEL_R  5   // vertex colour * one channel of the texture (the page's glyph atlas)
#define CK_CHANNEL_G  6
#define CK_CHANNEL_B  7
#define CK_MATRIX     8   // ColorMatrix * (texture * vertex colour)
#define CK_GREY       9   // luminance of texture * vertex colour
#define CK_DARKNESS  10   // black, covering where the texture is transparent

// Parameters the game sets on every effect (CoreEffectWad.AddEffect looks each one up by name).
float4 xCameraPos;        // xy: camera centre in world units; zw: world -> clip scale
float  xCameraAspect;
float2 FlipVector;        // (1,1) = no flip, (-1,1) = mirror x about FlipCenter
float2 FlipCenter;
float  Illumination;
float  t;
float4x4 ColorMatrix;
float  Fade;
texture xTexture;
texture ExtraTexture1;
texture ExtraTexture2;

sampler MainSampler : register(s1) = sampler_state { Texture = <xTexture>; };

struct CkVertex { float4 clip : POSITION0; float4 colour : COLOR0; float2 uv : TEXCOORD0; };

CkVertex CkVS(float2 world : POSITION0, float2 uv : TEXCOORD0, float4 colour : COLOR0)
{
    CkVertex v;
    float2 p = FlipCenter - FlipVector * (world - FlipCenter);   // mirrored about FlipCenter when FlipVector is -1
    v.clip = float4((p.x - xCameraPos.x) * xCameraPos.z / xCameraAspect, (p.y - xCameraPos.y) * xCameraPos.w, 0, 1);
    v.colour = float4(colour.rgb * Illumination, colour.a);
    v.uv = uv;
    return v;
}

float CkRadial(float2 uv) { float2 d = uv - 0.5; return dot(d, d) * 4; }   // 0 at the centre, 1 on the inscribed circle

float4 CkPS(CkVertex v) : COLOR0
{
    float4 tex = tex2D(MainSampler, v.uv);
#if CK_MODE == CK_ALPHA_ONLY
    return v.colour * tex.a;
#elif CK_MODE == CK_DISC || CK_MODE == CK_SHELL || CK_MODE == CK_LIGHT
    float r = CkRadial(v.uv);
  #if CK_MODE == CK_LIGHT
    float a = v.colour.a * saturate(Fade * (1 - r) / 4);
  #else
    float a = v.colour.a * saturate(25 * (1 - r));          // a short ramp just inside the rim
  #endif
  #if CK_MODE == CK_SHELL
    a *= saturate(1.25 * r * r) * tex.a;                   // transparent middle, solid toward the rim
    return float4(v.colour.rgb * tex.rgb * a, a);
  #else
    return float4(v.colour.rgb * a, a);
  #endif
#elif CK_MODE == CK_CHANNEL_R
    return v.colour * tex.r;
#elif CK_MODE == CK_CHANNEL_G
    return v.colour * tex.g;
#elif CK_MODE == CK_CHANNEL_B
    return v.colour * tex.b;
#elif CK_MODE == CK_MATRIX
    return mul(ColorMatrix, tex * v.colour);
#elif CK_MODE == CK_GREY
    float4 c = tex * v.colour;
    float y = dot(c.rgb, float3(0.2126, 0.7152, 0.0722));
    return float4(y, y, y, c.a);
#elif CK_MODE == CK_DARKNESS
    return float4(0, 0, 0, 1 - tex.a);
#else
    return tex * v.colour;
#endif
}

technique Simplest
{
    pass P0
    {
        VertexShader = compile vs_2_0 CkVS();
        PixelShader = compile ps_2_0 CkPS();
    }
}
