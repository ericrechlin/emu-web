// DOSLINK on the page's HP-IL loop. J-F Garnier's ILPer 2.11 and Christoph
// Giesselink's Visual C++ version (ILDoslink 1.06, DosLinkDev.cpp) give the
// device: accessory ID 78, default address 29, device ID DOSLINK, one byte
// per data frame, EOT at the end of the input file. The Windows program
// reaches a separate ILDoslink program over TCP/IP; a page has no sockets, so
// the device is on the loop itself. The files are of the in-memory file
// system: the page puts the file the user chose in the input file, and
// offers the output file for download. The input stream keeps its position
// between the talk bursts, the output stream between the listen bursts; a
// device clear (SDC, DCL) or a new file closes them, as in ILPer.
//
// This program is free software; you can redistribute it and/or modify it
// under the terms of the GNU General Public License as published by the
// Free Software Foundation; either version 2 of the License, or (at your
// option) any later version. See COPYING.GPL-2-PLUS.TXT.
#include "../../third_party/emu71plus/core/ilper/IldevBase.h"
#include <cstdio>
#include <mutex>
#include <string>
#include <emscripten.h>
extern "C" void WebLoopChanged(void);

namespace
{
class CDosLinkDev : public CIldevBase
{
public:
	CDosLinkDev() : CIldevBase(false)
	{
		m_byAID = 78;						// Accessory ID = general interface
		m_byDEFADDR = 29;					// default address after AAU
		m_strDID = "DOSLINK";				// Device ID
	}
	~CDosLinkDev() override { ClearDevice(); }

	void SetOutFile(const char *name)		// a new outfile name closes the current one
	{
		std::lock_guard<std::mutex> lock(m_lock);
		CloseOut();
		m_strOutFile = name;
	}
	void SetInFile(const char *name)		// a new infile name closes the current one
	{
		std::lock_guard<std::mutex> lock(m_lock);
		CloseIn();
		m_strInFile = name;
	}
	void ClearDevice() override
	{
		std::lock_guard<std::mutex> lock(m_lock);
		CloseIn();
		CloseOut();
	}
	void FlushOut()
	{
		std::lock_guard<std::mutex> lock(m_lock);
		if (m_out != nullptr) fflush(m_out);
	}

private:
	std::mutex m_lock;
	std::string m_strOutFile, m_strInFile;
	FILE *m_in = nullptr, *m_out = nullptr;

	void CloseIn() { if (m_in != nullptr) { fclose(m_in); m_in = nullptr; } }
	void CloseOut() { if (m_out != nullptr) { fclose(m_out); m_out = nullptr; } }

	void InData(WORD wFrame) override		// listener: an incoming character goes to the outfile
	{
		std::lock_guard<std::mutex> lock(m_lock);
		if (m_out == nullptr && !m_strOutFile.empty()) m_out = fopen(m_strOutFile.c_str(), "wb");
		if (m_out != nullptr) fputc(wFrame, m_out);
	}
	WORD OutData(WORD) override				// talker: the next character of the infile, EOT at its end
	{
		std::lock_guard<std::mutex> lock(m_lock);
		int data = EOF;

		if (m_in == nullptr && !m_strInFile.empty()) m_in = fopen(m_strInFile.c_str(), "rb");
		if (m_in != nullptr) data = fgetc(m_in);
		return data != EOF ? static_cast<WORD>(data) : 0x540;
	}
};

CDosLinkDev device;
volatile bool enabled = false;
}

extern "C"
{

WORD HpilDoslinkFrame(WORD frame) { return device.Device(frame); }

// The loop position of the device, as the other internal devices report it:
// last on the loop while it is on, off the loop otherwise
int HpilDoslinkOn(void) { return enabled ? 1 : 0; }

EMSCRIPTEN_KEEPALIVE void emuDoslinkEnable(int on)
{
	bool was = enabled;

	enabled = on != 0;
	if (!enabled) device.ClearDevice();
	if (was != enabled) WebLoopChanged();		// Doslink joined or left the loop
}
EMSCRIPTEN_KEEPALIVE int emuDoslinkEnabled(void) { return enabled ? 1 : 0; }
EMSCRIPTEN_KEEPALIVE void emuDoslinkSetIn(const char *path) { device.SetInFile(path ? path : ""); }
EMSCRIPTEN_KEEPALIVE void emuDoslinkSetOut(const char *path) { device.SetOutFile(path ? path : ""); }
EMSCRIPTEN_KEEPALIVE void emuDoslinkFlush(void) { device.FlushOut(); }
// Clear pointer: the "C" button of ILDoslink (OnCloseall -> ClearDevice), as
// CLEAR :DOSLINK or CLEAR :LOOP do on the loop. It closes both files: the
// next read starts the input file from its beginning again, the next write
// starts the output file over. The file names stay.
EMSCRIPTEN_KEEPALIVE void emuDoslinkClear(void) { device.ClearDevice(); }

}
