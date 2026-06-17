import { S3Client, GetObjectCommand } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";
import { NextRequest, NextResponse } from "next/server";

export async function GET(request: NextRequest) {
  const searchParams = request.nextUrl.searchParams;
  const key = searchParams.get("key");

  if (!key) {
    return NextResponse.json({ error: "key parameter is required" }, { status: 400 });
  }

  const accountId = process.env.R2_ACCOUNT_ID;
  const accessKeyId = process.env.R2_ACCESS_KEY_ID;
  const secretAccessKey = process.env.R2_SECRET_ACCESS_KEY;
  const bucketName = process.env.R2_BUCKET_NAME || "trading-system";

  if (!accountId || !accessKeyId || !secretAccessKey) {
    return NextResponse.json({ error: "R2 credentials are not configured on the server" }, { status: 500 });
  }

  try {
    const s3 = new S3Client({
      region: "auto",
      endpoint: `https://${accountId}.r2.cloudflarestorage.com`,
      credentials: {
        accessKeyId,
        secretAccessKey,
      },
    });

    const command = new GetObjectCommand({
      Bucket: bucketName,
      Key: key,
    });

    // 1시간(3600초) 유효한 Presigned URL 발급
    const signedUrl = await getSignedUrl(s3, command, { expiresIn: 3600 });
    
    // 서명된 URL로 리다이렉트
    return NextResponse.redirect(signedUrl);
  } catch (error: any) {
    console.error("Presigned URL 발급 중 오류:", error.message);
    return NextResponse.json({ error: "Failed to generate presigned URL" }, { status: 500 });
  }
}
